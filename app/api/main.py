import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from arq import ArqRedis, create_pool
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api import admin
from app.api.admin.web import Panel
from app.api.health import router as health_router
from app.api.payments import router as payments_router
from app.config import Settings, get_settings
from app.crypto import panel_cipher
from app.db import create_engine, create_sessions
from app.errors import collect, keep_shipping
from app.logs import setup_logging
from app.queue import ArqWorkQueue, redis_settings
from app.repositories.admins import SessionRepository
from app.repositories.health import HealthRepository
from app.repositories.limits import LimitRepository
from app.services.access import AccessService
from app.services.admin.accounts import AccountService
from app.services.admin.overview import Overview
from app.services.admin.requests import RequestPanel
from app.services.admin.templates import TemplatePanel
from app.services.checks import CheckService
from app.services.fixes import FixService
from app.services.health import HealthService
from app.services.limits import DailyLimit
from app.services.payments import PaymentService, build_providers
from app.services.trials import TrialService
from app.storage import open_storage
from app.tariffs import load_tariffs


class WithoutQuery(logging.Filter):
    """Addresses are logged without what was searched for: it may be a number of a person."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, path, *rest = record.args
            record.args = (client, method, str(path).partition("?")[0], *rest)
        return True


def build_panel(
    settings: Settings, engine: AsyncEngine, redis: ArqRedis, payments: PaymentService
) -> Panel:
    sessions, storage, queue = create_sessions(engine), open_storage(settings), ArqWorkQueue(redis)
    checks = CheckService(sessions, storage, queue, DailyLimit(LimitRepository(redis)))
    templates = TemplatePanel(sessions, settings.use_draft_templates)
    return Panel(
        accounts=AccountService(sessions, SessionRepository(redis), panel_cipher(settings)),
        templates=templates,
        trials=TrialService(sessions, storage, queue),
        requests=RequestPanel(sessions, storage, templates),
        overview=Overview(sessions),
        access=AccessService(sessions, storage),
        checks=checks,
        fixes=FixService(sessions, storage, queue, checks),
        payments=payments,
        payment_test_mode=settings.payment_test_mode,
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    redis = await create_pool(redis_settings(settings))
    shipping = asyncio.create_task(keep_shipping(app.state.errors, redis))
    repository = HealthRepository(settings, engine, redis)
    app.state.health_service = HealthService(
        {
            "database": repository.ping_database,
            "redis": repository.ping_redis,
            "storage": repository.ping_storage,
        }
    )
    tariffs = load_tariffs()
    payments = PaymentService(create_sessions(engine), ArqWorkQueue(redis), tariffs)
    app.state.payment_providers = build_providers(settings, payments, tariffs)
    app.state.panel = build_panel(settings, engine, redis, payments)
    try:
        yield
    finally:
        shipping.cancel()
        await redis.aclose()
        await engine.dispose()


def create_app() -> FastAPI:
    setup_logging(get_settings().log_level)
    logging.getLogger("uvicorn.access").addFilter(WithoutQuery())
    # The description of the addresses is not published.
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(health_router)
    app.include_router(payments_router)
    admin.install(app)
    app.state.errors = collect("api")
    return app
