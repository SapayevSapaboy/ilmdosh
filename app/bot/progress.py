"""Sends what has changed in the database: progress, ready files and notices.

The worker and the payment addresses have no access to Telegram: they only change the database.
"""

import asyncio
import logging
import time
from collections import Counter
from typing import Any

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import BufferedInputFile, InputMediaDocument

from app.bot import keyboards
from app.bot.context import Services
from app.bot.file_names import changes_name, fixed_name, report_name
from app.bot.messages import fix_text, notice_text, status_text
from app.i18n import DEFAULT_LANG, translate
from app.logs import log_failure
from app.models.enums import CheckStatus, FixStatus
from app.services.checks import CheckView
from app.services.fixes import FixView
from app.services.notices import TO_ADMIN, NoticeService, NoticeView

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 2
MAX_FAILURES = 10
# A message that must not be lost is tried again after this time.
PAUSE_SECONDS = 600


class Notifier:
    """One kind of messages. Every message is sent until it succeeds or is clearly impossible."""

    title = ""

    def __init__(self, bot: Bot) -> None:
        self._bot = bot
        self._failures: Counter[int] = Counter()
        self._paused: dict[int, float] = {}

    async def pending(self) -> list[int]:
        raise NotImplementedError

    async def view(self, item_id: int) -> Any | None:
        raise NotImplementedError

    async def show(self, view: Any) -> None:
        raise NotImplementedError

    async def mark(self, view: Any) -> None:
        raise NotImplementedError

    def required(self, view: Any) -> bool:
        """Whether the message is kept until it can be sent."""
        return False

    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after)
            except Exception as exc:
                log_failure(logger, self.title, exc)
            await asyncio.sleep(INTERVAL_SECONDS)

    async def tick(self) -> None:
        for item_id in await self.pending():
            if self._paused.get(item_id, 0) > time.monotonic():
                continue
            view = await self.view(item_id)
            if view is None:
                continue
            impossible = False
            try:
                await self.show(view)
            except TelegramForbiddenError:
                # The bot is blocked. Files stay in the list of works.
                impossible = True
            except TelegramRetryAfter:
                raise
            except (TelegramNetworkError, TelegramServerError) as exc:
                log_failure(logger, f"{self.title} {item_id}", exc)
                continue
            except Exception as exc:
                log_failure(logger, f"{self.title} {item_id}", exc)
                self._failures[item_id] += 1
                if self._failures[item_id] < MAX_FAILURES:
                    continue
                impossible = True
            if impossible and self.required(view):
                logger.warning("%s %s could not be delivered yet", self.title, item_id)
                self._paused[item_id] = time.monotonic() + PAUSE_SECONDS
                continue
            self._failures.pop(item_id, None)
            self._paused.pop(item_id, None)
            await self.mark(view)

    async def _edit(self, view: CheckView | FixView, text: str, reply_markup) -> int | None:
        """Change the progress message. Returns the id of a new one if it had to be sent."""
        if view.message_id is not None:
            try:
                await self._bot.edit_message_text(
                    text,
                    chat_id=view.telegram_id,
                    message_id=view.message_id,
                    reply_markup=reply_markup,
                )
                return None
            except TelegramBadRequest as exc:
                if "not modified" in exc.message:
                    return None
        # There is no message yet, or the student has deleted it.
        sent = await self._bot.send_message(view.telegram_id, text, reply_markup=reply_markup)
        return sent.message_id


class ProgressNotifier(Notifier):
    """Progress of checks and the reports."""

    title = "Progress of check"

    def __init__(self, bot: Bot, services: Services) -> None:
        super().__init__(bot)
        self._services, self._checks = services, services.checks

    async def pending(self) -> list[int]:
        return await self._checks.not_shown()

    async def view(self, item_id: int) -> CheckView | None:
        return await self._checks.view(item_id)

    async def mark(self, view: CheckView) -> None:
        await self._checks.mark_shown(view.id, view.status)

    async def show(self, view: CheckView) -> None:
        if view.status != CheckStatus.DONE:
            failed = view.status == CheckStatus.FAILED
            markup = keyboards.after_failure(view) if failed else None
            await self._edit(view, status_text(view), markup)
            return
        report = await self._checks.report(view)
        await self._edit(view, status_text(view), None)
        free = await self._services.orders.free_offered(view)
        markup = keyboards.report(view.id, view.lang, self._services.price_for(view), free)
        await self._bot.send_document(
            view.telegram_id,
            BufferedInputFile(report, report_name(view.file_name, view.lang)),
            caption=translate("bot.ask_useful", view.lang),
            reply_markup=markup,
        )


class FixNotifier(Notifier):
    """Progress of paid files and the fixed files."""

    title = "Progress of fix"

    def __init__(self, bot: Bot, services: Services) -> None:
        super().__init__(bot)
        self._services, self._fixes = services, services.fixes

    async def pending(self) -> list[int]:
        return await self._fixes.not_shown()

    async def view(self, item_id: int) -> FixView | None:
        return await self._fixes.view(item_id)

    async def mark(self, view: FixView) -> None:
        await self._fixes.mark_shown(view.id, view.status)

    async def show(self, view: FixView) -> None:
        media = None
        if view.status == FixStatus.DONE:
            media = fixed_files(view, *await self._fixes.files(view))
        if new_id := await self._edit(view, fix_text(view), keyboards.after_fix(view)):
            await self._fixes.set_message(view.id, new_id)
        if media:
            await self._bot.send_media_group(view.telegram_id, media)


def fixed_files(view: FixView, fixed: bytes, changes: bytes) -> list[InputMediaDocument]:
    names = (fixed_name(view.file_name, view.lang), changes_name(view.file_name, view.lang))
    return [
        InputMediaDocument(media=BufferedInputFile(data, name))
        for name, data in zip(names, (fixed, changes), strict=True)
    ]


class NoticeNotifier(Notifier):
    """Notices that must reach a person. Those to the administrator are never dropped."""

    title = "Notice"

    def __init__(self, bot: Bot, notices: NoticeService, admin_id: int | None) -> None:
        super().__init__(bot)
        self._notices, self._admin_id = notices, admin_id

    async def pending(self) -> list[int]:
        return await self._notices.unsent(with_admin=self._admin_id is not None)

    async def view(self, item_id: int) -> NoticeView | None:
        return await self._notices.view(item_id)

    async def mark(self, view: NoticeView) -> None:
        await self._notices.mark_sent(view.id)

    def required(self, view: NoticeView) -> bool:
        return view.kind in TO_ADMIN

    async def show(self, view: NoticeView) -> None:
        to_admin = view.kind in TO_ADMIN
        lang = DEFAULT_LANG if to_admin else view.lang
        await self._bot.send_message(
            self._admin_id if to_admin else view.telegram_id,
            notice_text(view, lang),
            reply_markup=keyboards.notice(view, lang),
        )
