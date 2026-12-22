"""Buying a fixed file, new versions of a bought work, and the decisions of the administrator."""

import logging

from aiogram import Bot, F, Router
from aiogram.filters import Filter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.bot import keyboards
from app.bot.context import Services, Texts, edit
from app.bot.handlers.check import download, refusal
from app.bot.keyboards import AdminButton, BuyButton, FreeButton, OrderButton
from app.bot.messages import free_text, order_text
from app.bot.progress import fixed_files
from app.logs import log_failure
from app.services.checks import CheckRefused
from app.services.fixes import FixRefused
from app.services.orders import OrderRefused
from app.services.users import UserView

logger = logging.getLogger(__name__)
router = Router()


class UploadFlow(StatesGroup):
    file = State()


@router.callback_query(BuyButton.filter())
async def buy(
    callback: CallbackQuery,
    callback_data: BuyButton,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    view = await services.checks.view(callback_data.check_id, user.id)
    if view is None:
        await callback.answer(t("bot.work_gone"), show_alert=True)
        return
    if services.price_for(view) is None:
        await callback.answer(t("bot.order_nothing"), show_alert=True)
        return
    try:
        order = await services.orders.create(view, user.id)
    except OrderRefused as exc:
        await callback.answer(t(f"bot.order_{exc.code}"), show_alert=True)
        return
    await callback.answer()
    links = {
        provider.title: provider.create_link(order.id, order.price, services.bot_link, t.lang)
        for provider in services.providers.values()
    }
    text = order_text(order, view, services.orders.tariff, t.lang)
    await callback.message.answer(text, reply_markup=keyboards.pay(links, t.lang))


@router.callback_query(FreeButton.filter())
async def fix_for_free(
    callback: CallbackQuery,
    callback_data: FreeButton,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    """The only free file is not spent by one careless press: the student confirms it."""
    if callback_data.action == "later":
        await callback.answer()
        await edit(callback, t("bot.free_later"))
        return
    view = await services.checks.view(callback_data.check_id, user.id)
    if view is None:
        await callback.answer(t("bot.work_gone"), show_alert=True)
        return
    if callback_data.action == "ask":
        if not await services.orders.free_offered(view):
            await callback.answer(t("bot.order_free_used"), show_alert=True)
            return
        await callback.answer()
        markup = keyboards.confirm_free(view.id, t.lang)
        await callback.message.answer(free_text(view, t.lang), reply_markup=markup)
        return
    try:
        fix_id = await services.orders.open_free(view, user.id, callback.message.message_id)
    except OrderRefused as exc:
        await callback.answer(t(f"bot.order_{exc.code}"), show_alert=True)
        return
    await callback.answer()
    # The same message shows the progress. It is changed before the work can begin.
    await edit(callback, t("bot.free_queued"))
    await services.fixes.enqueue(fix_id)


@router.callback_query(OrderButton.filter(F.action == "files"))
async def send_files(
    callback: CallbackQuery,
    callback_data: OrderButton,
    user: UserView,
    t: Texts,
    services: Services,
    bot: Bot,
) -> None:
    view = await services.fixes.latest(callback_data.order_id, user.id)
    if view is None:
        await callback.answer(t("bot.work_gone"), show_alert=True)
        return
    await callback.answer()
    files = await services.fixes.files(view)
    await bot.send_media_group(callback.from_user.id, fixed_files(view, *files))


@router.callback_query(OrderButton.filter(F.action == "upload"))
async def ask_new_version(
    callback: CallbackQuery,
    callback_data: OrderButton,
    state: FSMContext,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    try:
        order = await services.fixes.ensure_accepts(callback_data.order_id, user.id)
    except FixRefused as exc:
        await callback.answer(t(f"bot.upload_{exc.code}"), show_alert=True)
        return
    await callback.answer()
    await state.clear()
    await state.set_state(UploadFlow.file)
    await state.set_data({"order_id": order.id})
    text = t("bot.ask_new_version", number=order.id, count=order.attempts_left)
    await callback.message.answer(text)


@router.message(UploadFlow.file, F.document)
async def receive_new_version(
    message: Message, state: FSMContext, user: UserView, t: Texts, services: Services, bot: Bot
) -> None:
    if key := refusal(message.document):
        await message.answer(t(key))
        return
    order_id = (await state.get_data())["order_id"]
    try:
        await services.fixes.ensure_accepts(order_id, user.id)
    except FixRefused as exc:
        await state.clear()
        await message.answer(t(f"bot.upload_{exc.code}"))
        return
    # Accepted only after it has been saved, as in the free check.
    progress = await message.answer(t("bot.status_loading"))
    try:
        data = await download(bot, message.document)
        name = message.document.file_name
        await services.fixes.submit(order_id, user.id, progress.message_id, data, name)
    except FixRefused as exc:
        await progress.edit_text(t(f"bot.upload_{exc.code}"))
    except Exception as exc:
        log_failure(logger, "Receiving a new version", exc)
        await progress.edit_text(t("bot.upload_failed"))
    else:
        await state.clear()


@router.message(UploadFlow.file)
async def not_a_file(message: Message, t: Texts) -> None:
    await message.answer(t("bot.file_wrong_type"))


@router.callback_query(OrderButton.filter(F.action == "ask"))
async def ask_delete(callback: CallbackQuery, callback_data: OrderButton, t: Texts) -> None:
    await callback.answer()
    order_id = callback_data.order_id
    markup = keyboards.confirm_delete_files(order_id, t.lang)
    await callback.message.answer(t("bot.ask_delete_files", number=order_id), reply_markup=markup)


@router.callback_query(OrderButton.filter(F.action == "delete"))
async def delete_files(
    callback: CallbackQuery,
    callback_data: OrderButton,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    try:
        deleted = await services.fixes.delete_files(callback_data.order_id, user.id)
    except CheckRefused as exc:
        await callback.answer(t(f"bot.refused_{exc.code}"), show_alert=True)
        return
    await callback.answer()
    await edit(callback, t("bot.deleted" if deleted else "bot.work_gone"))


class IsAdmin(Filter):
    async def __call__(self, callback: CallbackQuery, services: Services) -> bool:
        return services.admin_id is not None and callback.from_user.id == services.admin_id


@router.callback_query(IsAdmin(), AdminButton.filter(F.action.in_({"refund", "refund_no"})))
async def ask_refunded(callback: CallbackQuery, callback_data: AdminButton, t: Texts) -> None:
    """The first press only asks: the student is told that the money has been returned."""
    await callback.answer()
    sure = callback_data.action == "refund"
    markup = keyboards.refund(callback_data.id, t.lang, sure)
    await edit(callback, callback.message.text, markup)


@router.callback_query(
    IsAdmin(), AdminButton.filter(F.action.in_({"refund_sure", "allow", "reject"}))
)
async def decide(
    callback: CallbackQuery, callback_data: AdminButton, t: Texts, services: Services
) -> None:
    action, actor = callback_data.action, f"telegram:{callback.from_user.id}"
    if action == "refund_sure":
        done = await services.payments.mark_refunded(callback_data.id, actor)
    else:
        done = await services.fixes.decide(callback_data.id, action == "allow", actor)
    await callback.answer()
    result = t(f"admin.{action}" if done else "admin.already")
    await edit(callback, f"{callback.message.text}\n\n{result}")
