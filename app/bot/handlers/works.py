"""The list of works, their deletion, and the questions under a report."""

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from app.bot import keyboards
from app.bot.context import Services, Texts, edit
from app.bot.file_names import report_name
from app.bot.keyboards import AnswerButton, WorkButton
from app.bot.messages import money, orders_text, work_text, works_text
from app.models.enums import CheckStatus
from app.services.checks import CheckRefused
from app.services.users import UserView

router = Router()


@router.message(F.text.in_(keyboards.menu_texts("works")))
async def show_works(
    message: Message, state: FSMContext, user: UserView, t: Texts, services: Services
) -> None:
    await state.clear()
    works = await services.checks.works(user.id)
    bought = await services.orders.bought(user.id)
    fixable = {
        view.id
        for view in works
        if view.document_id not in bought and services.price_for(view) is not None
    }
    free = {view.id for view in works if await services.orders.free_offered(view)}
    markup = keyboards.works(works, fixable, free, t.lang)
    await message.answer(works_text(works, t.lang), reply_markup=markup)
    orders = await services.orders.opened(user.id)
    if orders:
        latest = {order.id: await services.fixes.latest(order.id, user.id) for order in orders}
        with_files = {order_id for order_id, fix in latest.items() if fix}
        markup = keyboards.orders(orders, with_files, t.lang)
        await message.answer(orders_text(orders, t.lang), reply_markup=markup)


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
    report = BufferedInputFile(
        await services.checks.report(view), report_name(view.file_name, t.lang)
    )
    markup = keyboards.complaint(view.id, t.lang)
    await callback.message.answer_document(report, reply_markup=markup)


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
    try:
        deleted = await services.checks.delete(view.document_id, user.id) if view else None
    except CheckRefused as exc:
        await callback.answer(t(f"bot.refused_{exc.code}"), show_alert=True)
        return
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
    price = services.orders.tariff.price
    values = {question: callback_data.yes}
    if question == "would_buy":
        values["price"] = price
    if not await services.checks.answer(callback_data.check_id, user.id, **values):
        await callback.answer(t("bot.work_gone"), show_alert=True)
        return
    await callback.answer()
    view = await services.checks.view(callback_data.check_id, user.id)
    if question == "useful" and view and await services.orders.free_offered(view):
        caption, markup = t("bot.thanks"), keyboards.free_fix(view.id, t.lang)
    elif question == "useful" and view and services.price_for(view) is not None:
        caption, markup = t("bot.thanks"), keyboards.buy(view.id, t.lang, price)
    elif question == "useful":
        caption = t("bot.ask_would_buy", price=money(price))
        markup = keyboards.would_buy(callback_data.check_id, t.lang)
    else:
        caption, markup = t("bot.thanks"), None
    if isinstance(callback.message, Message):
        await callback.message.edit_caption(caption=caption, reply_markup=markup)
    else:
        await callback.message.answer(caption, reply_markup=markup)
