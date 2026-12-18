"""The list of works, their deletion, and the questions under a report."""

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from app.bot import keyboards
from app.bot.context import Services, Texts, edit
from app.bot.keyboards import AnswerButton, WorkButton
from app.bot.messages import work_text, works_text
from app.models.enums import CheckStatus
from app.services.checks import FIX_PRICE
from app.services.users import UserView

router = Router()


def price(amount: int) -> str:
    return f"{amount:,}".replace(",", " ")


@router.message(F.text.in_(keyboards.menu_texts("works")))
async def show_works(
    message: Message, state: FSMContext, user: UserView, t: Texts, services: Services
) -> None:
    await state.clear()
    works = await services.checks.works(user.id)
    await message.answer(works_text(works, t.lang), reply_markup=keyboards.works(works, t.lang))


@router.callback_query(WorkButton.filter(F.action == "report"))
async def send_report(
    callback: CallbackQuery,
    callback_data: WorkButton,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    view = await services.checks.view(callback_data.check_id, user.id)
    if view is None or view.status != CheckStatus.DONE:
        await callback.answer(t("bot.work_gone"), show_alert=True)
        return
    await callback.answer()
    report = BufferedInputFile(await services.checks.report(view), t("bot.report_file"))
    await callback.message.answer_document(report)


@router.callback_query(WorkButton.filter(F.action == "ask"))
async def ask_delete(
    callback: CallbackQuery,
    callback_data: WorkButton,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    view = await services.checks.view(callback_data.check_id, user.id)
    if view is None:
        await callback.answer(t("bot.work_gone"), show_alert=True)
        return
    await callback.answer()
    text = t("bot.ask_delete", work=work_text(view, t.lang))
    markup = keyboards.confirm_delete(view.id, t.lang)
    await callback.message.answer(text, reply_markup=markup)


@router.callback_query(WorkButton.filter(F.action == "keep"))
async def keep(callback: CallbackQuery, t: Texts) -> None:
    await callback.answer()
    await edit(callback, t("bot.kept"))


@router.callback_query(WorkButton.filter(F.action == "delete"))
async def delete(
    callback: CallbackQuery,
    callback_data: WorkButton,
    user: UserView,
    t: Texts,
    services: Services,
    bot: Bot,
) -> None:
    view = await services.checks.view(callback_data.check_id, user.id)
    deleted = await services.checks.delete(view.document_id, user.id) if view else None
    await callback.answer()
    if deleted is None:
        await edit(callback, t("bot.work_gone"))
        return
    await edit(callback, t("bot.deleted"))
    for message_id in deleted.message_ids:
        try:
            await bot.edit_message_text(
                t("bot.status_deleted"), chat_id=callback.from_user.id, message_id=message_id
            )
        except TelegramBadRequest:
            pass  # The student has deleted the message.


@router.callback_query(AnswerButton.filter(F.question.in_({"useful", "would_buy"})))
async def receive_answer(
    callback: CallbackQuery,
    callback_data: AnswerButton,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    question = callback_data.question
    values = {question: callback_data.yes}
    if not await services.checks.answer(callback_data.check_id, user.id, **values):
        await callback.answer(t("bot.work_gone"), show_alert=True)
        return
    await callback.answer()
    if question == "useful":
        caption = t("bot.ask_would_buy", price=price(FIX_PRICE))
        markup = keyboards.question("would_buy", callback_data.check_id, t.lang)
    else:
        caption, markup = t("bot.thanks"), None
    if isinstance(callback.message, Message):
        await callback.message.edit_caption(caption=caption, reply_markup=markup)
    else:
        await callback.message.answer(caption, reply_markup=markup)
