"""The student says that the result of a check is wrong."""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.bot import keyboards
from app.bot.context import Services, Texts, edit
from app.bot.keyboards import ComplaintButton
from app.models.enums import CheckStatus
from app.services.users import UserView

router = Router()


class ComplaintFlow(StatesGroup):
    comment = State()


@router.callback_query(ComplaintButton.filter(F.action == "ask"))
async def ask_comment(
    callback: CallbackQuery,
    callback_data: ComplaintButton,
    state: FSMContext,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    view = await services.checks.view(callback_data.check_id, user.id)
    if view is None or view.status != CheckStatus.DONE:
        await callback.answer(t("bot.work_gone"), show_alert=True)
        return
    await callback.answer()
    await state.clear()
    await state.set_state(ComplaintFlow.comment)
    await state.set_data({"check_id": view.id})
    # The report stays in the chat, so this is a new message.
    markup = keyboards.no_comment(view.id, t.lang)
    await callback.message.answer(t("bot.ask_complaint"), reply_markup=markup)


@router.message(ComplaintFlow.comment, F.text)
async def receive_comment(
    message: Message, state: FSMContext, user: UserView, t: Texts, services: Services
) -> None:
    check_id = (await state.get_data())["check_id"]
    await state.clear()
    sent = await services.checks.complain(check_id, user.id, message.text)
    await message.answer(t("bot.complaint_sent" if sent else "bot.complaint_known"))


@router.callback_query(ComplaintButton.filter(F.action == "send"))
async def send_without_comment(
    callback: CallbackQuery,
    callback_data: ComplaintButton,
    state: FSMContext,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    await callback.answer()
    if await state.get_state() == ComplaintFlow.comment.state:
        await state.clear()
    sent = await services.checks.complain(callback_data.check_id, user.id, None)
    await edit(callback, t("bot.complaint_sent" if sent else "bot.complaint_known"))


@router.message(ComplaintFlow.comment)
async def not_a_text(message: Message, state: FSMContext, t: Texts) -> None:
    markup = keyboards.no_comment((await state.get_data())["check_id"], t.lang)
    await message.answer(t("bot.ask_complaint"), reply_markup=markup)
