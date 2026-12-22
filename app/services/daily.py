"""The numbers of a day, which the administrator gets in the evening."""

from dataclasses import dataclass
from datetime import date, timedelta

from app.db import Sessions
from app.models.enums import PaymentStatus
from app.repositories.limits import LimitRepository
from app.repositories.panel import PanelRepository
from app.services.limits import MESSAGES, TASHKENT, day_start, utc_now

# In Tashkent. Students work in the evening too, so the report is not sent earlier.
REPORT_HOUR = 22
NAME = "daily_report"
# Money that was received, even if it was returned later.
RECEIVED = (PaymentStatus.PAID, PaymentStatus.REFUND_PENDING, PaymentStatus.REFUNDED)


@dataclass(frozen=True)
class DayNumbers:
    day: date
    joined: int = 0
    active: int = 0
    left: int = 0
    checks: int = 0
    failed: int = 0
    plans: int = 0
    questions: int = 0
    orders: int = 0
    revenue: int = 0


class DailyReportService:
    def __init__(self, sessions: Sessions, limits: LimitRepository, clock=utc_now) -> None:
        self._sessions, self._limits, self._clock = sessions, limits, clock

    async def due(self) -> date | None:
        """The day whose report must be sent now, if it has not been sent."""
        moment = self._clock().astimezone(TASHKENT)
        if moment.hour < REPORT_HOUR or await self._limits.marked(moment.date(), NAME):
            return None
        return moment.date()

    async def sent(self, day: date) -> None:
        await self._limits.mark(day, NAME)

    async def numbers(self, day: date) -> DayNumbers:
        start, end = day_start(day), day_start(day + timedelta(days=1))
        async with self._sessions() as session:
            repository = PanelRepository(session)
            activity = await repository.activity(start, end)
            rows = [
                *await repository.checks_by_day(day),
                *await repository.orders_by_day(start),
                *await repository.money_by_day(start, RECEIVED),
            ]
        values = {"checks": 0, "failed": 0, "orders": 0, "revenue": 0}
        for row in rows:
            if row["day"] != day:
                continue
            for name, value in row.items():
                name = {"done": "checks"}.get(name, name)
                if name in values:
                    values[name] += value or 0
        return DayNumbers(
            day=day,
            questions=await self._limits.counted(day, MESSAGES),
            **dict(activity),
            **values,
        )
