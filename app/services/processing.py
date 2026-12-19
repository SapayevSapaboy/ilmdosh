"""Runs queued checks inside the worker. Nothing here talks to Telegram."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta

from app.db import Sessions
from app.logs import log_failure
from app.models import Document
from app.models.enums import CheckStatus
from app.queue import WorkQueue
from app.repositories.checks import ACTIVE, CheckRepository
from app.repositories.templates import TemplateRepository
from app.repositories.users import UserRepository
from app.services.catalog import source_of
from app.services.checks import to_row
from app.services.limits import DailyLimit, today, utc_now
from app.services.reports import TemplateSource
from app.services.templates import TemplateService
from app.storage import Storage
from docengine.issues import Issue, Severity
from docengine.template import TemplateConfig

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 300
# A check that waits longer may have been lost from the queue.
REQUEUE_AFTER = timedelta(minutes=2)
# Longer than any check may run: its worker has died.
ABANDONED_AFTER = timedelta(seconds=TIMEOUT_SECONDS, minutes=3)


@dataclass(frozen=True)
class EngineJob:
    data: bytes
    config: TemplateConfig
    source: TemplateSource
    lang: str
    # Fix the file instead of reporting its problems.
    fix: bool = False
    # The work that was paid for, to compare the file with.
    fingerprint: list[int] | None = None
    # Check the file even when it does not look like a dissertation.
    confirmed: bool = False


@dataclass(frozen=True)
class EngineResult:
    """Either an error code, or the issues and the report."""

    error: str | None = None
    # For the administrator: where the program has failed. Never holds words of the file.
    detail: str | None = None
    issues: list[Issue] = field(default_factory=list)
    page_count: int | None = None
    converted: bool = False
    report: bytes = b""
    # Only after fixing.
    fixed: bytes = b""
    changes: bytes = b""
    fixed_count: int = 0
    remaining_count: int = 0
    fingerprint: list[int] = field(default_factory=list)
    similarity: float | None = None


Engine = Callable[[EngineJob], Awaitable[EngineResult]]


async def load_job(
    sessions: Sessions,
    storage: Storage,
    document: Document,
    use_drafts: bool,
    fix: bool = False,
    fingerprint: list[int] | None = None,
    confirmed: bool = False,
) -> EngineJob:
    async with sessions() as session:
        repository = TemplateRepository(session)
        resolved = await TemplateService(repository, use_drafts).resolve_chosen(
            document.template_id
        )
        source = await source_of(resolved.template, repository)
        user = await UserRepository(session).get(document.user_id)
    data = await storage.get(document.file_key)
    return EngineJob(data, resolved.config, source, user.lang, fix, fingerprint, confirmed)


class CheckProcessor:
    def __init__(
        self,
        sessions: Sessions,
        storage: Storage,
        queue: WorkQueue,
        limit: DailyLimit,
        engine: Engine,
        use_drafts: bool,
        timeout: float = TIMEOUT_SECONDS,
    ) -> None:
        self._sessions = sessions
        self._storage = storage
        self._queue = queue
        self._limit = limit
        self._engine = engine
        self._use_drafts = use_drafts
        self._timeout = timeout

    async def process(self, check_id: int) -> None:
        async with self._sessions.begin() as session:
            row = await CheckRepository(session).locked(check_id)
            if row is None or row[0].status not in ACTIVE:
                return
            check, document = row
            check.status, check.started_at = CheckStatus.RUNNING, utc_now()
        detail = None
        try:
            async with asyncio.timeout(self._timeout):
                job = await load_job(
                    self._sessions,
                    self._storage,
                    document,
                    self._use_drafts,
                    confirmed=check.confirmed,
                )
                result = await self._engine(job)
            if result.error is None:
                await self._finish(check_id, document.file_key, result)
                return
            error, detail = result.error, result.detail
        except TimeoutError:
            error = "timeout"
        except Exception as exc:
            log_failure(logger, f"Check {check_id}", exc)
            error, detail = "internal", type(exc).__name__
        await self.fail(check_id, error, detail)

    async def _finish(self, check_id: int, file_key: str, result: EngineResult) -> None:
        report_key = f"{file_key.rsplit('/', 1)[0]}/report.pdf"
        await self._storage.put(report_key, result.report)
        async with self._sessions.begin() as session:
            repository = CheckRepository(session)
            row = await repository.locked(check_id)
            # The student may have deleted the work while it was being checked.
            wanted = row is not None and row[0].status == CheckStatus.RUNNING
            if wanted:
                check = row[0]
                await repository.add_issues(check_id, [to_row(issue) for issue in result.issues])
                check.issues_count = sum(i.severity != Severity.INFO for i in result.issues)
                check.page_count, check.converted = result.page_count, result.converted
                check.report_key = report_key
                check.status, check.finished_at = CheckStatus.DONE, utc_now()
                await repository.count(today(), row[1].template_id, done=1)
        if not wanted:
            await self._storage.delete(report_key)

    async def fail(self, check_id: int, error: str, detail: str | None = None) -> None:
        async with self._sessions.begin() as session:
            repository = CheckRepository(session)
            row = await repository.locked(check_id)
            if row is None or row[0].status not in ACTIVE:
                return
            check, document = row
            check.status, check.error, check.error_detail = CheckStatus.FAILED, error, detail
            check.finished_at = utc_now()
            await repository.count(today(), document.template_id, failed=1)
        # A check without a result is not counted.
        await self._limit.give_back(document.user_id, document.file_key)

    async def recover(self) -> None:
        """Nobody should wait forever because a queue entry or a worker was lost."""
        async with self._sessions() as session:
            repository = CheckRepository(session)
            queued = await repository.queued_before(utc_now() - REQUEUE_AFTER)
            abandoned = await repository.running_before(utc_now() - ABANDONED_AFTER)
        for check_id in queued:
            await self._queue.enqueue(check_id)
        for check_id in abandoned:
            await self.fail(check_id, "timeout")
