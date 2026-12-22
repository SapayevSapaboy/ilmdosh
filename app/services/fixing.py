"""Fixes paid files inside the worker. Nothing here talks to Telegram or to a payment provider."""

import asyncio
import logging

from app.db import Sessions
from app.logs import log_failure
from app.models import Notice
from app.models.enums import FixStatus, NoticeKind, OrderStatus, PaymentStatus
from app.queue import WorkQueue
from app.repositories.orders import FREE, WORKING, OrderRepository
from app.services.checks import RETRYABLE
from app.services.fixes import locked_fix
from app.services.limits import utc_now
from app.services.order_status import change_status
from app.services.processing import (
    ABANDONED_AFTER,
    REQUEUE_AFTER,
    TIMEOUT_SECONDS,
    Engine,
    EngineResult,
    load_job,
)
from app.storage import Storage

logger = logging.getLogger(__name__)

# The same file may pass the second time when the server was busy.
MAX_TRIES = 2
# A new version of a work normally keeps far more, two works on one topic share far less.
SAME_WORK = 0.5


class FixProcessor:
    def __init__(
        self,
        sessions: Sessions,
        storage: Storage,
        queue: WorkQueue,
        engine: Engine,
        use_drafts: bool,
        timeout: float = TIMEOUT_SECONDS,
    ) -> None:
        self._sessions = sessions
        self._storage = storage
        self._queue = queue
        self._engine = engine
        self._use_drafts = use_drafts
        self._timeout = timeout

    async def process(self, fix_id: int) -> None:
        async with self._sessions.begin() as session:
            repository, fix, order = await locked_fix(session, fix_id)
            if fix is None or fix.status not in WORKING:
                return
            fix.status, fix.started_at = FixStatus.RUNNING, utc_now()
            fix.tries += 1
            fingerprint = None if fix.is_first else order.fingerprint
            document = await repository.document(fix.document_id)
            # Known before the files exist, so that they are never forgotten.
            folder = document.file_key.rsplit("/", 1)[0]
            fix.result_key = f"{folder}/fixed-{fix_id}.docx"
            fix.changes_key = f"{folder}/changes-{fix_id}.docx"
            keys = fix.result_key, fix.changes_key
        detail = None
        try:
            async with asyncio.timeout(self._timeout):
                job = await load_job(
                    self._sessions,
                    self._storage,
                    document,
                    self._use_drafts,
                    fix=True,
                    fingerprint=fingerprint,
                )
                result = await self._engine(job)
            error, detail = result.error, result.detail
            if error is None and fix.is_first and not result.fixed_count:
                error = "nothing_fixed"
            if error is None:
                await self._finish(fix_id, keys, result)
                return
        except TimeoutError:
            error = "timeout"
        except Exception as exc:
            log_failure(logger, f"Fix {fix_id}", exc)
            error, detail = "internal", type(exc).__name__
        await self.fail(fix_id, error, detail)

    async def _finish(self, fix_id: int, keys: tuple[str, str], result: EngineResult) -> None:
        for key, data in zip(keys, (result.fixed, result.changes), strict=True):
            await self._storage.put(key, data)
        async with self._sessions.begin() as session:
            repository, fix, order = await locked_fix(session, fix_id)
            # The money may have been returned while the file was being fixed.
            wanted = fix is not None and fix.status == FixStatus.RUNNING
            if wanted:
                fix.fixed_count = result.fixed_count
                fix.remaining_count = result.remaining_count
                fix.similarity = result.similarity
                fix.finished_at = utc_now()
                if fix.is_first:
                    order.fingerprint = result.fingerprint
                if result.similarity is not None and result.similarity < SAME_WORK:
                    fix.status = FixStatus.REVIEW
                    await repository.add(
                        Notice(kind=NoticeKind.ADMIN_REVIEW, order_id=order.id, fix_id=fix_id)
                    )
                else:
                    fix.status = FixStatus.DONE
        if not wanted:
            await self._storage.delete(*keys)

    async def fail(self, fix_id: int, error: str, detail: str | None = None) -> None:
        async with self._sessions.begin() as session:
            repository, fix, order = await locked_fix(session, fix_id)
            if fix is None or fix.status not in WORKING:
                return
            if error in RETRYABLE and fix.tries < MAX_TRIES:
                # The regular recovery puts it into the queue again.
                fix.status = FixStatus.QUEUED
                return
            fix.status, fix.error, fix.finished_at = FixStatus.FAILED, error, utc_now()
            fix.error_detail = detail
            if not fix.is_first:
                order.attempts_left += 1
                return
            if order.tariff == FREE:
                change_status(order, OrderStatus.CANCELLED)
                return
            # The work that was paid for cannot be fixed. A person returns the money.
            change_status(order, OrderStatus.REFUND_PENDING)
            for payment in await repository.payments(order.id, PaymentStatus.PAID):
                payment.status = PaymentStatus.REFUND_PENDING
                await repository.add(
                    Notice(kind=NoticeKind.ADMIN_REFUND, order_id=order.id, payment_id=payment.id)
                )

    async def recover(self) -> None:
        async with self._sessions() as session:
            repository = OrderRepository(session)
            queued = await repository.fixes_queued_before(utc_now() - REQUEUE_AFTER)
            abandoned = await repository.fixes_running_before(utc_now() - ABANDONED_AFTER)
        for fix_id in queued:
            await self._queue.enqueue_fix(fix_id)
        for fix_id in abandoned:
            await self.fail(fix_id, "timeout")
