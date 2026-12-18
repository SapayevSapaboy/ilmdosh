from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import Settings
from app.storage import s3_client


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

    async def ping_storage(self) -> None:
        async with s3_client(self._settings) as s3:
            await s3.head_bucket(Bucket=self._settings.s3_bucket)
