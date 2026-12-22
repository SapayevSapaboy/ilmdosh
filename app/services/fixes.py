"""Fixed files as the student and the administrator see them."""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.db import Sessions
from app.logs import log_failure
from app.models import AuditLog, Document, Fix, Order
from app.models.enums import FixStatus, NoticeKind, OrderStatus, PaymentStatus
from app.queue import WorkQueue
from app.repositories.checks import CheckRepository
from app.repositories.orders import OrderRepository
from app.services.audit import write_audit
from app.services.checks import KEEP_DAYS, CheckService
from app.services.limits import utc_now
from app.services.names import clean_name
from app.services.order_status import change_status, reopen
from app.services.orders import OrderView, order_view
from app.services.refused import Refused
from app.storage import Storage

logger = logging.getLogger(__name__)


class FixRefused(Exception):
    """The file is not accepted. The code is "closed" or "active"."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class FixView:
    id: int
    telegram_id: int
    lang: str
    order: OrderView
    status: FixStatus
    is_first: bool
    error: str | None
    similarity: float | None
    fixed_count: int
    remaining_count: int
    result_key: str | None
    changes_key: str | None
    message_id: int | None
    delete_at: datetime
    file_name: str | None = None


class FixService:
    def __init__(
        self, sessions: Sessions, storage: Storage, queue: WorkQueue, checks: CheckService
    ) -> None:
        self._sessions = sessions
        self._storage = storage
        self._queue = queue
        self._checks = checks

    async def ensure_accepts(self, order_id: int, user_id: int) -> OrderView:
        """Raises FixRefused when another version of the work cannot be sent now."""
        async with self._sessions() as session:
            repository = OrderRepository(session)
            return await self._accepting(repository, await repository.get(order_id), user_id)

    @staticmethod
    async def _accepting(
        repository: OrderRepository, order: Order | None, user_id: int
    ) -> OrderView:
        if order is None or order.user_id != user_id:
            raise FixRefused("closed")
        if await repository.active_fix(order.id):
            raise FixRefused("active")
        view = order_view(order)
        if not view.accepts_files:
            raise FixRefused("closed")
        return view

    async def enqueue(self, fix_id: int) -> None:
        """The order is open already: when the queue is down, the regular recovery finds it."""
        try:
            await self._queue.enqueue_fix(fix_id)
        except Exception as exc:
            log_failure(logger, f"Queueing of fix {fix_id}", exc)

    async def submit(
        self, order_id: int, user_id: int, message_id: int, data: bytes, name: str | None = None
    ) -> int:
        """Send the next version of the paid work."""
        async with self._sessions.begin() as session:
            repository = OrderRepository(session)
            order = await repository.locked(order_id)
            await self._accepting(repository, order, user_id)
            order.attempts_left -= 1
            document = Document(
                user_id=user_id,
                template_id=order.template_id,
                file_key=f"documents/{uuid.uuid4().hex}/source",
                file_name=clean_name(name),
                delete_at=utc_now() + timedelta(days=KEEP_DAYS),
            )
            await repository.add(document)
            fix = Fix(
                order_id=order_id,
                document_id=document.id,
                is_first=False,
                message_id=message_id,
            )
            await repository.add(fix)
        try:
            await self._storage.put(document.file_key, data)
            await self._queue.enqueue_fix(fix.id)
        except BaseException:
            async with self._sessions.begin() as session:
                repository = OrderRepository(session)
                order = await repository.locked(order_id)
                order.attempts_left += 1
                await self._storage.delete(document.file_key)
                await CheckRepository(session).remove(await repository.document(document.id))
            raise
        return fix.id

    async def view(self, fix_id: int) -> FixView | None:
        async with self._sessions() as session:
            repository = OrderRepository(session)
            fix = await repository.fix(fix_id)
            if fix is None:
                return None
            order = await repository.get(fix.order_id)
            user = await repository.user(order.user_id)
            document = await repository.document(fix.document_id)
            return FixView(
                id=fix.id,
                telegram_id=user.telegram_id,
                lang=user.lang,
                order=order_view(order),
                status=fix.status,
                is_first=fix.is_first,
                error=fix.error,
                similarity=fix.similarity,
                fixed_count=fix.fixed_count,
                remaining_count=fix.remaining_count,
                result_key=fix.result_key,
                changes_key=fix.changes_key,
                message_id=fix.message_id,
                delete_at=document.delete_at,
                file_name=document.file_name,
            )

    async def files(self, view: FixView) -> tuple[bytes, bytes]:
        """The fixed file and the list of changes."""
        return await self._storage.get(view.result_key), await self._storage.get(view.changes_key)

    async def latest(self, order_id: int, user_id: int) -> FixView | None:
        """The last ready file of the order that is not deleted yet."""
        async with self._sessions() as session:
            repository = OrderRepository(session)
            order = await repository.get(order_id)
            if order is None or order.user_id != user_id:
                return None
            ready = [f.id for f in await repository.fixes_of_order(order_id) if f.status == "done"]
        return await self.view(ready[-1]) if ready else None

    async def delete_files(self, order_id: int, user_id: int) -> bool:
        """Delete every file of the order. Raises CheckRefused while one is being fixed."""
        async with self._sessions() as session:
            repository = OrderRepository(session)
            order = await repository.get(order_id)
            if order is None or order.user_id != user_id:
                return False
            documents = {fix.document_id for fix in await repository.fixes_of_order(order_id)}
        for document_id in sorted(documents):
            await self._checks.delete(document_id, user_id)
        return True

    async def not_shown(self) -> list[int]:
        async with self._sessions() as session:
            return await OrderRepository(session).fixes_not_shown(50)

    async def set_message(self, fix_id: int, message_id: int) -> None:
        async with self._sessions.begin() as session:
            if fix := await OrderRepository(session).fix(fix_id):
                fix.message_id = message_id

    async def mark_shown(self, fix_id: int, status: FixStatus) -> None:
        async with self._sessions.begin() as session:
            repository, fix, order = await locked_fix(session, fix_id)
            if fix is None or fix.status != status:
                return
            fix.shown_status = status.value
            if status == FixStatus.DONE and order.status == OrderStatus.PAID:
                change_status(order, OrderStatus.DELIVERED)

    async def restart(self, fix_id: int, actor: str, may_reopen: bool) -> None:
        """The administrator repeats a failed file.

        may_reopen: the file that was paid for may be repeated too. Its money is then not returned.
        """
        async with self._sessions.begin() as session:
            repository, fix, order = await locked_fix(session, fix_id)
            if fix is None or not restartable(fix, order) or await repository.active_fix(order.id):
                raise Refused("not_failed")
            if fix.is_first:
                if not may_reopen:
                    raise Refused("role")
                await self._reopen(repository, order)
            else:
                order.attempts_left -= 1
            fix.status, fix.tries = FixStatus.QUEUED, 0
            # The message about the failure is changed when the work begins.
            fix.shown_status = FixStatus.QUEUED.value
            fix.error = fix.error_detail = fix.started_at = fix.finished_at = None
            write_audit(session, actor, "fix.restarted", "fix", fix_id)
        await self._queue.enqueue_fix(fix_id)

    @staticmethod
    async def _reopen(repository: OrderRepository, order: Order) -> None:
        """Only the payment that has opened the order is kept. A second one is still returned."""
        waiting = await repository.payments(order.id, PaymentStatus.REFUND_PENDING)
        payment = next((p for p in waiting if p.performed_at == order.paid_at), None)
        if payment is None:
            raise Refused("not_failed")
        reopen(order)
        payment.status = PaymentStatus.PAID
        await repository.drop_unsent(NoticeKind.ADMIN_REFUND, payment.id)

    async def decide(self, fix_id: int, approve: bool, actor: str) -> bool:
        """The administrator decides whether the file is another version of the paid work."""
        async with self._sessions.begin() as session:
            repository, fix, order = await locked_fix(session, fix_id)
            if fix is None or fix.status != FixStatus.REVIEW:
                return False
            unwanted = []
            if approve:
                fix.status = FixStatus.DONE
            else:
                unwanted = [fix.result_key, fix.changes_key]
                fix.status, fix.error = FixStatus.FAILED, "other_work"
                fix.result_key = fix.changes_key = None
                order.attempts_left += 1
            fix.finished_at = utc_now()
            await repository.add(
                AuditLog(
                    actor=actor,
                    action="fix.approved" if approve else "fix.rejected",
                    object_type="fix",
                    object_id=str(fix_id),
                )
            )
            await self._storage.delete(*filter(None, unwanted))
            return True


def restartable(fix: Fix, order: Order) -> bool:
    if fix.status != FixStatus.FAILED or fix.error in ("other_work", "refunded"):
        return False
    if fix.is_first:
        return order.status == OrderStatus.REFUND_PENDING and order.paid_at is not None
    return order_view(order).accepts_files


async def locked_fix(session, fix_id: int) -> tuple[OrderRepository, Fix | None, Order | None]:
    """The order is locked before its file is read, as everywhere."""
    repository = OrderRepository(session)
    fix = await repository.fix(fix_id)
    if fix is None:
        return repository, None, None
    order = await repository.locked(fix.order_id)
    return repository, await repository.fix(fix_id), order
