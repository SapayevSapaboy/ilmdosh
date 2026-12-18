"""The queue of checks. Only the id of a check is ever put into Redis."""

from typing import Protocol

from arq.connections import ArqRedis, RedisSettings

from app.config import Settings

CHECK_JOB = "run_check"


class CheckQueue(Protocol):
    async def enqueue(self, check_id: int) -> None: ...


class ArqCheckQueue:
    def __init__(self, redis: ArqRedis) -> None:
        self._redis = redis

    async def enqueue(self, check_id: int) -> None:
        """Does nothing when the check is in the queue already."""
        await self._redis.enqueue_job(CHECK_JOB, check_id, _job_id=f"check-{check_id}")


def redis_settings(settings: Settings) -> RedisSettings:
    return RedisSettings(host=settings.redis_host, port=settings.redis_port)
