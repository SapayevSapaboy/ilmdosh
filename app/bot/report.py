"""Sends the numbers of the day to the administrator once in the evening."""

import asyncio
import logging

from aiogram import Bot

from app.i18n import translate
from app.logs import log_failure
from app.services.daily import DailyReportService, DayNumbers

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 60


def report_text(numbers: DayNumbers) -> str:
    return translate("admin.daily_report").format(
        day=numbers.day.strftime("%d.%m.%Y"),
        joined=numbers.joined,
        active=numbers.active,
        left=numbers.left,
        checks=numbers.checks,
        failed=numbers.failed,
        plans=numbers.plans,
        questions=numbers.questions,
        orders=numbers.orders,
        revenue=f"{numbers.revenue:,}".replace(",", " "),
    )


class DailyReporter:
    def __init__(self, bot: Bot, service: DailyReportService, admin_id: int) -> None:
        self._bot, self._service, self._admin_id = bot, service, admin_id

    async def run(self) -> None:
        while True:
            await asyncio.sleep(INTERVAL_SECONDS)
            try:
                await self.tick()
            except Exception as exc:
                # It is tried again in a minute.
                log_failure(logger, "Daily report", exc)

    async def tick(self) -> None:
        day = await self._service.due()
        if day is None:
            return
        text = report_text(await self._service.numbers(day))
        await self._bot.send_message(self._admin_id, text)
        await self._service.sent(day)
