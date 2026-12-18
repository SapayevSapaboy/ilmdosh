"""Keeps the progress message of every check up to date and delivers reports.

The worker has no access to Telegram: it only changes the status in the database.
"""

import asyncio
import logging
from collections import Counter

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import BufferedInputFile

from app.bot import keyboards
from app.bot.messages import status_text
from app.i18n import translate
from app.logs import log_failure
from app.models.enums import CheckStatus
from app.services.checks import CheckService, CheckView

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 2
MAX_FAILURES = 10


class ProgressNotifier:
    def __init__(self, bot: Bot, checks: CheckService) -> None:
        self._bot = bot
        self._checks = checks
        self._failures: Counter[int] = Counter()

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after)
            except Exception as exc:
                log_failure(logger, "Progress", exc)
            await asyncio.sleep(INTERVAL_SECONDS)

    async def tick(self) -> None:
        for check_id in await self._checks.not_shown():
            view = await self._checks.view(check_id)
            if view is None:
                continue
            try:
                await self._show(view)
            except TelegramForbiddenError:
                pass  # The student has blocked the bot. The report stays in the list of works.
            except TelegramRetryAfter:
                raise
            except (TelegramNetworkError, TelegramServerError) as exc:
                log_failure(logger, f"Progress of check {check_id}", exc)
                continue
            except Exception as exc:
                log_failure(logger, f"Progress of check {check_id}", exc)
                self._failures[check_id] += 1
                if self._failures[check_id] < MAX_FAILURES:
                    continue
            self._failures.pop(check_id, None)
            await self._checks.mark_shown(check_id, view.status)

    async def _show(self, view: CheckView) -> None:
        if view.status != CheckStatus.DONE:
            failed = view.status == CheckStatus.FAILED
            await self._edit(view, keyboards.after_failure(view) if failed else None)
            return
        report = await self._checks.report(view)
        await self._edit(view, None)
        await self._bot.send_document(
            view.telegram_id,
            BufferedInputFile(report, translate("bot.report_file", view.lang)),
            caption=translate("bot.ask_useful", view.lang),
            reply_markup=keyboards.question("useful", view.id, view.lang),
        )

    async def _edit(self, view: CheckView, reply_markup) -> None:
        text = status_text(view)
        if view.message_id is not None:
            try:
                await self._bot.edit_message_text(
                    text,
                    chat_id=view.telegram_id,
                    message_id=view.message_id,
                    reply_markup=reply_markup,
                )
                return
            except TelegramBadRequest as exc:
                if "not modified" in exc.message:
                    return
        # The student has deleted the progress message.
        await self._bot.send_message(view.telegram_id, text, reply_markup=reply_markup)
