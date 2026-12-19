import logging
from typing import Any

from arq import cron, func

from app.config import get_settings
from app.db import create_engine, create_sessions
from app.logs import log_failure
from app.queue import CHECK_JOB, FIX_JOB, TRIAL_JOB, ArqWorkQueue, redis_settings
from app.repositories.limits import LimitRepository
from app.services.checks import CheckService
from app.services.fixing import FixProcessor
from app.services.limits import DailyLimit
from app.services.orders import OrderService
from app.services.processing import TIMEOUT_SECONDS, CheckProcessor
from app.services.trials import TrialProcessor
from app.storage import S3Storage
from app.tariffs import load_tariffs
from app.worker.engine import run_engine

logger = logging.getLogger(__name__)


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    ctx["db"] = create_engine(settings.database_url)
    sessions = create_sessions(ctx["db"])
    storage, queue = S3Storage(settings), ArqWorkQueue(ctx["redis"])
    limit = DailyLimit(LimitRepository(ctx["redis"]))
    ctx["processor"] = CheckProcessor(
        sessions, storage, queue, limit, run_engine, settings.use_draft_templates
    )
    ctx["fixer"] = FixProcessor(sessions, storage, queue, run_engine, settings.use_draft_templates)
    ctx["trials"] = TrialProcessor(
        sessions, storage, queue, run_engine, settings.use_draft_templates
    )
    ctx["orders"] = OrderService(sessions, load_tariffs())
    ctx["checks"] = CheckService(sessions, storage, queue, limit)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["db"].dispose()


async def run_check(ctx: dict[str, Any], check_id: int) -> None:
    try:
        await ctx["processor"].process(check_id)
    except Exception as exc:
        # The check stays unfinished, and the regular recovery finds it.
        log_failure(logger, f"Check {check_id}", exc)


async def run_fix(ctx: dict[str, Any], fix_id: int) -> None:
    try:
        await ctx["fixer"].process(fix_id)
    except Exception as exc:
        log_failure(logger, f"Fix {fix_id}", exc)


async def run_trial(ctx: dict[str, Any], trial_id: int) -> None:
    try:
        await ctx["trials"].process(trial_id)
    except Exception as exc:
        log_failure(logger, f"Trial {trial_id}", exc)


async def recover(ctx: dict[str, Any]) -> None:
    for step in (
        ctx["processor"].recover,
        ctx["fixer"].recover,
        ctx["trials"].recover,
        ctx["orders"].expire,
    ):
        try:
            await step()
        except Exception as exc:
            log_failure(logger, "Recovery", exc)


async def purge(ctx: dict[str, Any]) -> None:
    """Delete files whose time is over."""
    for step in (ctx["checks"].purge, ctx["trials"].purge):
        try:
            if count := await step():
                logger.info("Deleted %s expired works", count)
        except Exception as exc:
            log_failure(logger, "Purge", exc)


class WorkerSettings:
    functions = [
        func(
            function,
            name=name,
            # Results are not kept, so that the same file can be processed again.
            keep_result=0,
            # The service stops the work first.
            timeout=TIMEOUT_SECONDS + 60,
            max_tries=3,
        )
        for function, name in (
            (run_check, CHECK_JOB),
            (run_fix, FIX_JOB),
            (run_trial, TRIAL_JOB),
        )
    ]
    cron_jobs = [
        cron(recover, second=0, run_at_startup=True),
        cron(purge, minute={5, 35}, run_at_startup=True),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = redis_settings(get_settings())
    # LibreOffice needs a lot of memory.
    max_jobs = 2
    health_check_interval = 10
