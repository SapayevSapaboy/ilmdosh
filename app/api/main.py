import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from arq import create_pool
from fastapi import FastAPI

from app.api.health import router as health_router
from app.api.payments import router as payments_router
from app.config import get_settings
from app.db import create_engine, create_sessions
from app.queue import ArqWorkQueue, redis_settings
from app.repositories.health import HealthRepository
from app.services.health import HealthService
from app.services.payments import PaymentService, build_providers
from app.tariffs import load_tariffs


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    redis = await create_pool(redis_settings(settings))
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
    try:
        yield
    finally:
        await redis.aclose()
        await engine.dispose()


def create_app() -> FastAPI:
    logging.basicConfig(level=get_settings().log_level)
    app = FastAPI(title="Ilmdosh", lifespan=lifespan)
    app.include_router(health_router)
    app.include_router(payments_router)
    return app
