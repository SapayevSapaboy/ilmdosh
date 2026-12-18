import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.health import router as health_router
from app.config import get_settings
from app.repositories.health import HealthRepository
from app.services.health import HealthService


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    redis = Redis(host=settings.redis_host, port=settings.redis_port)
    repository = HealthRepository(settings, engine, redis)
    app.state.health_service = HealthService(
        {
            "database": repository.ping_database,
            "redis": repository.ping_redis,
            "storage": repository.ping_storage,
        }
    )
    try:
        yield
    finally:
        await redis.aclose()
        await engine.dispose()


def create_app() -> FastAPI:
    logging.basicConfig(level=get_settings().log_level)
    app = FastAPI(title="Ilmdosh", lifespan=lifespan)
    app.include_router(health_router)
    return app
