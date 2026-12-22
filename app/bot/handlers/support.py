"""The student writes to the team, and the administrator answers with a reply in Telegram.

Nothing of the conversation is kept: the number of the student is in the first line of the
message to the administrator, and the answer is a reply to that message.
"""

import re

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.bot.context import Services, Texts
from app.bot.keyboards import MenuButton
from app.i18n import translate
from app.services.limits import MESSAGES_PER_DAY
from app.services.users import UserView

# Questions of students; registered after the buttons of the menu.
router = Router()
# Answers of the administrator; registered before every dialogue.
replies = Router()

MAX_TEXT = 2000
# Only the first line is read: the text of the student comes later and may imitate it.
MARK = re.compile(r"✉️ #u(\d+)\b")


class SupportFlow(StatesGroup):
    text = State()


def student_of(message: Message, services: Services) -> int | None:
    """The student whose question the administrator answers."""
    replied = message.reply_to_message
    if services.admin_id is None or message.from_user.id != services.admin_id:
        return None
    if replied is None or replied.from_user is None or not replied.from_user.is_bot:
        return None
    found = MARK.match((replied.text or "").split("\n", 1)[0])
    return int(found.group(1)) if found else None


async def answers_a_student(message: Message, services: Services) -> bool:
    return student_of(message, services) is not None


@replies.message(answers_a_student)
async def answer_student(message: Message, t: Texts, services: Services) -> None:
    if not message.text:
        await message.answer(t("admin.support_text_only"))
        return
    telegram_id = student_of(message, services)
    lang = await services.users.language(telegram_id)
    if lang is None:
        await message.answer(t("admin.support_failed"))
        return
    text = translate("bot.support_answer", lang).format(text=message.text)
    try:
        await message.bot.send_message(telegram_id, text)
    except TelegramAPIError:
        await message.answer(t("admin.support_failed"))
        return
    await message.answer(t("admin.support_sent"))


@router.callback_query(MenuButton.filter(F.action == "contact"))
async def ask_question(
    callback: CallbackQuery, state: FSMContext, t: Texts, services: Services
) -> None:
    if services.admin_id is None or services.support is None:
        await callback.answer(t("bot.support_off"), show_alert=True)
        return
    await callback.answer()
    await state.clear()
    await state.set_state(SupportFlow.text)
    await callback.message.answer(t("bot.support_ask"))


@router.message(SupportFlow.text, F.text)
async def send_question(
    message: Message, state: FSMContext, user: UserView, t: Texts, services: Services
) -> None:
    if len(message.text) > MAX_TEXT:
        await message.answer(t("bot.support_too_long", limit=MAX_TEXT))
        return
    await state.clear()
    if not await services.support.take(user.id):
        await message.answer(t("bot.support_limit", limit=MESSAGES_PER_DAY))
        return
    sender = message.from_user
    text = translate("admin.support_question").format(
        telegram_id=sender.id,
        nick=f"@{sender.username}" if sender.username else "—",
        text=message.text,
    )
    await message.bot.send_message(services.admin_id, text)
    await message.answer(t("bot.support_sent"))


@router.message(SupportFlow.text)
async def not_a_text(message: Message, t: Texts) -> None:
    await message.answer(t("bot.support_ask"))
