from arq.constants import default_queue_name, health_check_key_suffix
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import Settings
from app.storage import s3_client

WORKER_KEY = default_queue_name + health_check_key_suffix
# The worker writes it while the engine answers.
ENGINE_KEY = "engine:alive"


class NoSign(Exception):
    """The service has not said for a while that it is alive."""


class HealthRepository:
    def __init__(self, settings: Settings, engine: AsyncEngine, redis: Redis) -> None:
        self._settings = settings
        self._engine = engine
        self._redis = redis

    async def ping_database(self) -> None:
        async with self._engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def ping_redis(self) -> None:
        await self._redis.ping()

    async def ping_worker(self) -> None:
        await self._seen(WORKER_KEY)

    async def ping_engine(self) -> None:
        await self._seen(ENGINE_KEY)

    async def _seen(self, key: str) -> None:
        if not await self._redis.exists(key):
            raise NoSign(key)

    async def ping_storage(self) -> None:
        async with s3_client(self._settings) as s3:
            await s3.head_bucket(Bucket=self._settings.s3_bucket)
