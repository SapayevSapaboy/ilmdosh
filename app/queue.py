"""The queue of the worker. Only ids are ever put into Redis."""

from typing import Protocol

from arq.connections import ArqRedis, RedisSettings

from app.config import Settings

CHECK_JOB = "run_check"
FIX_JOB = "run_fix"
TRIAL_JOB = "run_trial"


class WorkQueue(Protocol):
    async def enqueue(self, check_id: int) -> None: ...

    async def enqueue_fix(self, fix_id: int) -> None: ...

    async def enqueue_trial(self, trial_id: int) -> None: ...


class ArqWorkQueue:
    def __init__(self, redis: ArqRedis) -> None:
        self._redis = redis

    async def enqueue(self, check_id: int) -> None:
        """Does nothing when the check is in the queue already."""
        await self._redis.enqueue_job(CHECK_JOB, check_id, _job_id=f"check-{check_id}")

    async def enqueue_fix(self, fix_id: int) -> None:
        await self._redis.enqueue_job(FIX_JOB, fix_id, _job_id=f"fix-{fix_id}")

    async def enqueue_trial(self, trial_id: int) -> None:
        await self._redis.enqueue_job(TRIAL_JOB, trial_id, _job_id=f"trial-{trial_id}")


def redis_settings(settings: Settings) -> RedisSettings:
    password = settings.redis_password.get_secret_value()
    return RedisSettings(host=settings.redis_host, port=settings.redis_port, password=password)
