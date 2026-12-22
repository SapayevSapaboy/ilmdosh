"""Language, consent and the main menu."""

from aiogram import F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.filters import Command, CommandStart, or_f
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message

from app.bot import keyboards
from app.bot.context import PUBLIC, Services, Texts, ask_language, edit
from app.bot.keyboards import ConsentButton, LanguageButton, MenuButton
from app.services.checks import KEEP_DAYS
from app.services.limits import FREE_CHECKS_PER_DAY
from app.services.users import UserView

router = Router()


@router.message(CommandStart(), flags=PUBLIC)
async def start(message: Message, state: FSMContext, user: UserView, t: Texts) -> None:
    await state.clear()
    if user.consented:
        await message.answer(t("bot.menu"), reply_markup=keyboards.main_menu(t.lang))
    else:
        await message.answer(ask_language(), reply_markup=keyboards.languages())


@router.callback_query(LanguageButton.filter(F.code.in_(keyboards.LANGUAGES)), flags=PUBLIC)
async def choose_language(
    callback: CallbackQuery, callback_data: LanguageButton, user: UserView, services: Services
) -> None:
    await callback.answer()
    await services.users.set_language(user.id, callback_data.code)
    t = Texts(callback_data.code)
    if user.consented:
        await edit(callback, t("bot.language_changed"))
        await callback.message.answer(t("bot.menu"), reply_markup=keyboards.main_menu(t.lang))
    else:
        await edit(callback, t("bot.consent", days=KEEP_DAYS), keyboards.consent(t.lang))


@router.callback_query(ConsentButton.filter(), flags=PUBLIC)
async def answer_consent(
    callback: CallbackQuery,
    callback_data: ConsentButton,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    await callback.answer()
    if not callback_data.agree and not user.consented:
        await edit(callback, t("bot.consent_refused"), keyboards.consent(t.lang))
        return
    if not user.consented:
        await services.users.give_consent(user.id, callback.from_user.username)
    await edit(callback, t("bot.consent_given"))
    await callback.message.answer(t("bot.menu"), reply_markup=keyboards.main_menu(t.lang))


@router.my_chat_member(F.chat.type == ChatType.PRIVATE)
async def membership(event: ChatMemberUpdated, services: Services) -> None:
    """Telegram tells when the student stops the bot and when they start it again."""
    status = event.new_chat_member.status
    left = status in (ChatMemberStatus.KICKED, ChatMemberStatus.LEFT)
    await services.users.set_left(event.from_user.id, left)


@router.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext, t: Texts) -> None:
    """Forgets the question that waits. Files, checks and plans stay."""
    await state.clear()
    await message.answer(t("bot.cancelled"), reply_markup=keyboards.main_menu(t.lang))


@router.message(or_f(Command("help"), F.text.in_(keyboards.menu_texts("help"))))
async def show_help(message: Message, state: FSMContext, t: Texts) -> None:
    await state.clear()
    text = t("bot.help", days=KEEP_DAYS, limit=FREE_CHECKS_PER_DAY)
    await message.answer(text, reply_markup=keyboards.help_buttons(t.lang))


@router.callback_query(MenuButton.filter(F.action == "language"))
async def change_language(callback: CallbackQuery) -> None:
    await callback.answer()
    await callback.message.answer(ask_language(), reply_markup=keyboards.languages())
