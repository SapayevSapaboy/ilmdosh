"""Tells the administrator when a part of the system stops working, and when it works again."""

import asyncio
import logging

from aiogram import Bot

from app.i18n import translate
from app.logs import log_failure
from app.services.health import HealthService

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 60
# An update or a restart takes less time, and nobody has to know about it.
FAILURES = 3


class Watch:
    def __init__(self, bot: Bot, health: HealthService, admin_id: int) -> None:
        self._bot, self._health, self._admin_id = bot, health, admin_id
        self._failures = 0
        self._told: set[str] = set()

    async def run(self) -> None:
        while True:
            await asyncio.sleep(INTERVAL_SECONDS)
            try:
                await self.tick()
            except Exception as exc:
                log_failure(logger, "Notice about the state of the system", exc)

    async def tick(self) -> None:
        down = {name for name, works in (await self._health.check()).items() if not works}
        if "worker" in down:
            # Only the worker knows about the engine.
            down.discard("engine")
        self._failures = self._failures + 1 if down else 0
        if self._told and not down:
            await self._tell("admin.works_again")
            self._told = set()
        elif self._failures >= FAILURES and not down <= self._told:
            names = ", ".join(translate(f"service.{name}") for name in sorted(down))
            await self._tell("admin.down", names=names)
            self._told |= down

    async def _tell(self, key: str, **params: str) -> None:
        await self._bot.send_message(self._admin_id, translate(key).format(**params))
