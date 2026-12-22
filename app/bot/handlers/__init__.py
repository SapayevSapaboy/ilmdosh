import logging

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, ErrorEvent, Message

from app.bot import keyboards
from app.bot.context import Texts, UserMiddleware
from app.bot.flood import TooManyUpdates
from app.bot.handlers import (
    access,
    check,
    complaints,
    orders,
    plans,
    request,
    start,
    support,
    works,
)
from app.i18n import translate
from app.logs import log_failure

logger = logging.getLogger(__name__)


def build_router() -> Router:
    """Buttons of the menu come first, so that they work in the middle of any dialogue."""
    root = Router()
    root.message.filter(F.chat.type == ChatType.PRIVATE)
    root.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)
    last = Router()
    last.message.register(unknown_message)
    last.callback_query.register(unknown_button)
    root.include_routers(
        support.replies,
        start.router,
        works.router,
        plans.menu,
        orders.router,
        access.router,
        complaints.router,
        support.router,
        check.router,
        request.router,
        plans.router,
        last,
    )
    for router in root.sub_routers:
        router.message.middleware(UserMiddleware())
        router.callback_query.middleware(UserMiddleware())
    root.errors.register(failed)
    return root


async def unknown_message(message: Message, t: Texts) -> None:
    key = "bot.file_without_choice" if message.document else "bot.unknown"
    await message.answer(t(key), reply_markup=keyboards.main_menu(t.lang))


async def unknown_button(callback: CallbackQuery, t: Texts) -> None:
    await callback.answer(t("bot.start_again"), show_alert=True)


async def failed(event: ErrorEvent) -> None:
    """The text of an update and of an error may be personal, so neither is logged."""
    if isinstance(event.exception, TooManyUpdates):
        return  # An answer to each of them would only add to the flood.
    log_failure(logger, "Update", event.exception)
    update = event.update
    source = update.callback_query or update.message
    if source is None or source.from_user is None:
        return
    message = source.message if isinstance(source, CallbackQuery) else source
    try:
        await message.answer(translate("bot.error", source.from_user.language_code))
    except TelegramAPIError as exc:
        log_failure(logger, "Apology", exc)
