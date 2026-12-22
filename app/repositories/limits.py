from datetime import date

from redis.asyncio import Redis

KEEP_SECONDS = 2 * 24 * 3600

# Atomic, so that two files sent together cannot both take the last free check.
_TAKE = """
if redis.call('SISMEMBER', KEYS[1], ARGV[1]) == 1 then return 1 end
if redis.call('SCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 0 end
if tonumber(redis.call('GET', KEYS[2]) or '0') >= tonumber(ARGV[3]) then return 0 end
redis.call('SADD', KEYS[1], ARGV[1])
redis.call('EXPIRE', KEYS[1], ARGV[4])
redis.call('INCR', KEYS[2])
redis.call('EXPIRE', KEYS[2], ARGV[4])
return 1
"""


# A counter of a day that stops at the limit.
_COUNT = """
if tonumber(redis.call('GET', KEYS[1]) or '0') >= tonumber(ARGV[1]) then return 0 end
redis.call('INCR', KEYS[1])
redis.call('EXPIRE', KEYS[1], ARGV[2])
return 1
"""


class LimitRepository:
    """Files checked by a user on a day, and how many times the user has tried."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def take(self, user_id: int, day: date, file: str, limit: int, attempts: int) -> bool:
        keys = self._files(user_id, day), f"limit:attempts:{day}:{user_id}"
        return bool(await self._redis.eval(_TAKE, 2, *keys, file, limit, attempts, KEEP_SECONDS))

    async def give_back(self, user_id: int, day: date, file: str) -> None:
        await self._redis.srem(self._files(user_id, day), file)

    async def used(self, user_id: int, day: date) -> int:
        return await self._redis.scard(self._files(user_id, day))

    async def count(self, user_id: int, day: date, name: str, limit: int) -> bool:
        key = f"limit:{name}:{day}:{user_id}"
        return bool(await self._redis.eval(_COUNT, 1, key, limit, KEEP_SECONDS))

    async def counted(self, day: date, name: str) -> int:
        """All that was counted on the day by every user."""
        total = 0
        async for key in self._redis.scan_iter(match=f"limit:{name}:{day}:*", count=500):
            total += int(await self._redis.get(key) or 0)
        return total

    async def marked(self, day: date, name: str) -> bool:
        return bool(await self._redis.exists(f"done:{name}:{day}"))

    async def mark(self, day: date, name: str) -> None:
        await self._redis.set(f"done:{name}:{day}", 1, ex=KEEP_SECONDS)

    @staticmethod
    def _files(user_id: int, day: date) -> str:
        return f"limit:files:{day}:{user_id}"
