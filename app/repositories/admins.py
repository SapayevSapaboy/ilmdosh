"""Accounts of the panel in the database, their sessions and attempts to enter in Redis."""

import json
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Admin


class AdminRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, admin: Admin) -> None:
        self._session.add(admin)
        await self._session.flush()

    async def by_login(self, login: str) -> Admin | None:
        return await self._session.scalar(select(Admin).where(Admin.login == login))

    async def get(self, admin_id: int) -> Admin | None:
        return await self._session.get(Admin, admin_id)

    async def use_code(self, admin_id: int, step: int) -> bool:
        """False when this code or a later one has been used already."""
        query = (
            update(Admin)
            .where(Admin.id == admin_id, Admin.totp_step < step)
            .values(totp_step=step)
            .returning(Admin.id)
        )
        return await self._session.scalar(query) is not None


class SessionRepository:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def save(self, key: str, data: dict[str, Any], seconds: int) -> None:
        await self._redis.set(f"admin:session:{key}", json.dumps(data), ex=seconds)

    async def get(self, key: str) -> dict[str, Any] | None:
        data = await self._redis.get(f"admin:session:{key}")
        return json.loads(data) if data else None

    async def extend(self, key: str, seconds: int) -> None:
        await self._redis.expire(f"admin:session:{key}", seconds)

    async def delete(self, key: str) -> None:
        await self._redis.delete(f"admin:session:{key}")

    async def hit(self, key: str, seconds: int) -> int:
        """Count an attempt. The count is forgotten some time after the first one."""
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.set(f"admin:attempts:{key}", 0, ex=seconds, nx=True)
            pipe.incr(f"admin:attempts:{key}")
            return (await pipe.execute())[1]

    async def forget(self, key: str) -> None:
        await self._redis.delete(f"admin:attempts:{key}")
