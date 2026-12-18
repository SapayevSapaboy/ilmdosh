"""The student's university has no template: ask the administrator to add it."""

import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.bot import keyboards
from app.bot.context import Services, Texts, edit
from app.bot.handlers.check import MAX_FILE_BYTES, download, suffix_of
from app.bot.keyboards import RequestButton
from app.i18n import translate
from app.logs import log_failure
from app.services.users import UserView

logger = logging.getLogger(__name__)
router = Router()

MAX_NAME = 300


class RequestFlow(StatesGroup):
    name = State()
    file = State()


@router.callback_query(RequestButton.filter(F.action == "start"))
async def start_request(
    callback: CallbackQuery, state: FSMContext, user: UserView, t: Texts, services: Services
) -> None:
    await callback.answer()
    await state.clear()
    if not await services.users.can_request_template(user.id):
        await edit(callback, t("bot.request_limit"), keyboards.common_check(t.lang))
        return
    await state.set_state(RequestFlow.name)
    await edit(callback, t("bot.request_name"))


@router.message(RequestFlow.name, F.text)
async def receive_name(message: Message, state: FSMContext, t: Texts) -> None:
    name = " ".join(message.text.split())
    if not 3 <= len(name) <= MAX_NAME:
        await message.answer(t("bot.request_name"))
        return
    await state.update_data(name=name)
    await state.set_state(RequestFlow.file)
    await message.answer(t("bot.request_file"), reply_markup=keyboards.no_file(t.lang))


@router.message(RequestFlow.file, F.document)
async def receive_document(
    message: Message, state: FSMContext, user: UserView, t: Texts, services: Services, bot: Bot
) -> None:
    suffix = suffix_of(message.document)
    if suffix not in (".pdf", ".doc", ".docx"):
        await message.answer(t("bot.request_file"), reply_markup=keyboards.no_file(t.lang))
        return
    if (message.document.file_size or 0) > MAX_FILE_BYTES:
        await message.answer(t("bot.file_too_large"))
        return
    name = (await state.get_data())["name"]
    try:
        data = await download(bot, message.document)
        number = await services.users.request_template(user.id, name, data, suffix)
    except Exception as exc:
        log_failure(logger, "Receiving a requirement", exc)
        await message.answer(t("bot.upload_failed"))
        return
    await _finish(bot, message, state, t, services, number, name, with_file=True)


@router.callback_query(RequestFlow.file, RequestButton.filter(F.action == "no_file"))
async def request_without_document(
    callback: CallbackQuery,
    state: FSMContext,
    user: UserView,
    t: Texts,
    services: Services,
    bot: Bot,
) -> None:
    await callback.answer()
    name = (await state.get_data())["name"]
    number = await services.users.request_template(user.id, name, None)
    await _finish(bot, callback.message, state, t, services, number, name, with_file=False)


@router.message(RequestFlow.name)
async def wrong_name(message: Message, t: Texts) -> None:
    await message.answer(t("bot.request_name"))


@router.message(RequestFlow.file)
async def wrong_document(message: Message, t: Texts) -> None:
    await message.answer(t("bot.request_file"), reply_markup=keyboards.no_file(t.lang))


async def _finish(
    bot: Bot,
    message: Message,
    state: FSMContext,
    t: Texts,
    services: Services,
    number: int,
    name: str,
    with_file: bool,
) -> None:
    await state.clear()
    await message.answer(
        t("bot.request_accepted", number=number), reply_markup=keyboards.common_check(t.lang)
    )
    if services.admin_id is None:
        return
    try:
        key = "admin.request" if with_file else "admin.request_without_file"
        await bot.send_message(services.admin_id, translate(key).format(number=number, name=name))
        if with_file:
            # A copy does not show who has sent it.
            await bot.copy_message(services.admin_id, message.chat.id, message.message_id)
    except TelegramAPIError as exc:
        # The request itself is saved already.
        log_failure(logger, "Notice to the administrator", exc)
