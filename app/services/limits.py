from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.repositories.limits import LimitRepository

TASHKENT = ZoneInfo("Asia/Tashkent")
FREE_CHECKS_PER_DAY = 2
# A failed check is given back, but files that always fail must not occupy the worker all day.
ATTEMPTS_PER_DAY = 8
# Messages of a student to the team, so that nobody can flood the administrator.
MESSAGES_PER_DAY = 5
MESSAGES = "messages"


def utc_now() -> datetime:
    return datetime.now(UTC)


def today() -> date:
    """The calendar day in Tashkent."""
    return utc_now().astimezone(TASHKENT).date()


def day_start(day: date) -> datetime:
    return datetime.combine(day, time(), TASHKENT)


class DailyLimit:
    """Free checks per day. The day changes at midnight in Tashkent."""

    def __init__(self, repository: LimitRepository, clock=utc_now) -> None:
        self._repository = repository
        self._clock = clock

    def _today(self):
        return self._clock().astimezone(TASHKENT).date()

    async def take(self, user_id: int, file: str) -> bool:
        return await self._repository.take(
            user_id, self._today(), file, FREE_CHECKS_PER_DAY, ATTEMPTS_PER_DAY
        )

    async def give_back(self, user_id: int, file: str) -> None:
        # The check may have started before midnight.
        for days in (0, 1):
            await self._repository.give_back(user_id, self._today() - timedelta(days=days), file)

    async def left(self, user_id: int) -> int:
        return max(0, FREE_CHECKS_PER_DAY - await self._repository.used(user_id, self._today()))


class MessageLimit:
    """Messages of a student to the team per day in Tashkent."""

    def __init__(self, repository: LimitRepository, clock=utc_now) -> None:
        self._repository = repository
        self._clock = clock

    async def take(self, user_id: int) -> bool:
        day = self._clock().astimezone(TASHKENT).date()
        return await self._repository.count(user_id, day, MESSAGES, MESSAGES_PER_DAY)
