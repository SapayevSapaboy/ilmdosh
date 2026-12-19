"""A sample file checked against a template before students use it.

The panel puts the file into the storage, the worker checks it like any untrusted file.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta

from app.db import Sessions
from app.i18n import DEFAULT_LANG
from app.logs import log_failure
from app.models import TemplateTrial
from app.models.enums import CheckStatus
from app.queue import WorkQueue
from app.repositories.checks import ACTIVE
from app.repositories.templates import TemplateRepository
from app.repositories.trials import TrialRepository
from app.services.catalog import source_of
from app.services.limits import utc_now
from app.services.processing import (
    ABANDONED_AFTER,
    REQUEUE_AFTER,
    TIMEOUT_SECONDS,
    Engine,
    EngineJob,
)
from app.services.templates import TemplateService
from app.storage import Storage
from docengine.issues import Severity

logger = logging.getLogger(__name__)

# The report quotes the sample, so it is not kept long.
KEEP_TIME = timedelta(days=1)


@dataclass(frozen=True)
class TrialView:
    id: int
    template_id: int
    status: CheckStatus
    error: str | None
    issues_count: int
    page_count: int | None
    report_key: str | None

    @property
    def finished(self) -> bool:
        return self.status not in ACTIVE


class TrialService:
    """The side of the panel."""

    def __init__(self, sessions: Sessions, storage: Storage, queue: WorkQueue) -> None:
        self._sessions = sessions
        self._storage = storage
        self._queue = queue

    async def start(self, template_id: int, data: bytes, actor: str) -> int:
        key = f"trials/{uuid.uuid4().hex}/source"
        # The row comes first: a file without a row would never be deleted.
        async with self._sessions.begin() as session:
            trial = TemplateTrial(template_id=template_id, actor=actor, file_key=key)
            await TrialRepository(session).add(trial)
        await self._storage.put(key, data)
        await self._queue.enqueue_trial(trial.id)
        return trial.id

    async def view(self, trial_id: int) -> TrialView | None:
        async with self._sessions() as session:
            trial = await TrialRepository(session).get(trial_id)
            if trial is None:
                return None
            names = TrialView.__dataclass_fields__
            return TrialView(**{name: getattr(trial, name) for name in names})

    async def report(self, trial_id: int) -> bytes | None:
        trial = await self.view(trial_id)
        if trial is None or trial.report_key is None:
            return None
        return await self._storage.get(trial.report_key)


class TrialProcessor:
    """The side of the worker."""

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

    async def process(self, trial_id: int) -> None:
        async with self._sessions.begin() as session:
            trial = await TrialRepository(session).locked(trial_id)
            if trial is None or trial.status not in ACTIVE or trial.file_key is None:
                return
            trial.status, trial.started_at = CheckStatus.RUNNING, utc_now()
            key, template_id = trial.file_key, trial.template_id
            report_key = trial.report_key = f"{key.rsplit('/', 1)[0]}/report.pdf"
        try:
            async with asyncio.timeout(self._timeout):
                result = await self._engine(await self._job(key, template_id))
            error = result.error
            if error is None:
                await self._storage.put(report_key, result.report)
        except TimeoutError:
            error = "timeout"
        except Exception as exc:
            log_failure(logger, f"Trial {trial_id}", exc)
            error = "internal"
        async with self._sessions.begin() as session:
            trial = await TrialRepository(session).locked(trial_id)
            if trial is None or trial.status != CheckStatus.RUNNING:
                return
            if error is None:
                trial.status = CheckStatus.DONE
                trial.issues_count = sum(i.severity != Severity.INFO for i in result.issues)
                trial.page_count = result.page_count
            else:
                trial.status, trial.error, trial.report_key = CheckStatus.FAILED, error, None
            await self._storage.delete(key)
            trial.file_key = None

    async def _job(self, key: str, template_id: int) -> EngineJob:
        async with self._sessions() as session:
            repository = TemplateRepository(session)
            service = TemplateService(repository, self._use_drafts)
            resolved = await service.resolve_chosen(template_id)
            source = await source_of(resolved.template, repository)
        data = await self._storage.get(key)
        # The sample may be a few pages that show one requirement.
        return EngineJob(data, resolved.config, source, DEFAULT_LANG, confirmed=True)

    async def recover(self) -> None:
        async with self._sessions() as session:
            repository = TrialRepository(session)
            queued = await repository.waiting(CheckStatus.QUEUED, utc_now() - REQUEUE_AFTER)
        for trial_id in queued:
            await self._queue.enqueue_trial(trial_id)
        async with self._sessions.begin() as session:
            repository = TrialRepository(session)
            for trial_id in await repository.waiting(
                CheckStatus.RUNNING, utc_now() - ABANDONED_AFTER
            ):
                trial = await repository.locked(trial_id)
                trial.status, trial.error = CheckStatus.FAILED, "timeout"

    async def purge(self) -> int:
        async with self._sessions.begin() as session:
            repository = TrialRepository(session)
            outdated = await repository.older_than(utc_now() - KEEP_TIME)
            for trial in outdated:
                await self._storage.delete(*filter(None, (trial.file_key, trial.report_key)))
                await repository.remove(trial)
            return len(outdated)
