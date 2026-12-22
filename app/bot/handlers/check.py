"""University and faculty when they matter, language of the work, then the file."""

import asyncio
import io
import logging

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Document, Message

from app.bot import keyboards
from app.bot.context import Services, Texts, edit
from app.bot.keyboards import (
    FacultyButton,
    MenuButton,
    RetryButton,
    UniversityButton,
    WorkLangButton,
)
from app.bot.messages import source_lines
from app.logs import log_failure
from app.services.checks import CheckRefused
from app.services.users import UserView
from docengine.template import Lang

logger = logging.getLogger(__name__)
router = Router()

# The limit of the Bot API for files that a bot can download.
MAX_FILE_BYTES = 20 * 1024 * 1024
DOWNLOAD_SECONDS = 180
# Files are held in memory while they arrive.
_downloads = asyncio.Semaphore(10)


class CheckFlow(StatesGroup):
    university = State()
    file = State()


async def download(bot: Bot, document: Document) -> bytes:
    buffer = io.BytesIO()
    async with _downloads:
        await bot.download(document, destination=buffer, timeout=DOWNLOAD_SECONDS)
    return buffer.getvalue()


def suffix_of(document: Document) -> str:
    name = document.file_name or ""
    return "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""


def refusal(document: Document) -> str | None:
    """Why this file cannot be a dissertation: the key of the text."""
    suffix = suffix_of(document)
    if suffix == ".pdf" or document.mime_type == "application/pdf":
        return "bot.file_pdf"
    if suffix not in (".doc", ".docx"):
        return "bot.file_wrong_type"
    if (document.file_size or 0) > MAX_FILE_BYTES:
        return "bot.file_too_large"
    return None


@router.message(F.text.in_(keyboards.menu_texts("check")))
async def start_check(
    message: Message, state: FSMContext, user: UserView, t: Texts, services: Services
) -> None:
    await _start(message, state, user, t, services)


@router.callback_query(MenuButton.filter(F.action == "check"))
async def start_check_again(
    callback: CallbackQuery, state: FSMContext, user: UserView, t: Texts, services: Services
) -> None:
    await callback.answer()
    await _start(callback.message, state, user, t, services)


@router.message(StateFilter(None), F.document)
async def file_before_choice(
    message: Message, state: FSMContext, user: UserView, t: Texts, services: Services
) -> None:
    """A file says what the student wants, so the questions are asked at once."""
    if key := refusal(message.document):
        await message.answer(t(key))
        return
    await _start(message, state, user, t, services, t("bot.file_early") + "\n\n")


async def _start(
    message: Message,
    state: FSMContext,
    user: UserView,
    t: Texts,
    services: Services,
    reason: str = "",
) -> None:
    await state.clear()
    try:
        await services.checks.ensure_allowed(user.id)
    except CheckRefused as exc:
        await message.answer(t(f"bot.refused_{exc.code}"))
        return
    if not await services.catalog.university_matters():
        # All universities have one requirement, so there is nothing to choose.
        await state.set_state(CheckFlow.university)
        await state.set_data({"university_id": None, "faculties": []})
        await _repeat_language(message, None, t, services, reason)
        return
    last = None
    if user.university_id is not None:
        last = await services.catalog.university(user.university_id)
    await state.set_state(CheckFlow.university)
    markup = keyboards.universities([last] if last else [], t.lang)
    await message.answer(reason + t("bot.ask_university"), reply_markup=markup)


@router.message(CheckFlow.university, F.document)
async def file_before_answer(
    message: Message, state: FSMContext, user: UserView, t: Texts, services: Services
) -> None:
    """The file cannot be taken yet: the question that waits is repeated."""
    if key := refusal(message.document):
        await message.answer(t(key))
        return
    reason, data = t("bot.file_early") + "\n\n", await state.get_data()
    if "university_id" not in data:
        await _start(message, state, user, t, services, reason)
        return
    names = data.get("faculties") or []
    if names and "faculty" not in data:
        markup = keyboards.faculties(names, t.lang)
        await message.answer(reason + t("bot.ask_faculty"), reply_markup=markup)
    else:
        await _repeat_language(message, data["university_id"], t, services, reason)


async def _repeat_language(
    message: Message, university_id: int | None, t: Texts, services: Services, reason: str = ""
) -> None:
    codes = [lang.value for lang in await services.catalog.languages(university_id)]
    markup = keyboards.work_languages(codes, t.lang)
    await message.answer(reason + t("bot.ask_work_language"), reply_markup=markup)


@router.message(CheckFlow.university, F.text)
async def find_university(
    message: Message, state: FSMContext, t: Texts, services: Services
) -> None:
    if "university_id" in await state.get_data():
        if not await services.catalog.university_matters():
            await _repeat_language(message, None, t, services)
            return
    found = await services.catalog.search(message.text[:200])
    text = t("bot.universities_found" if found else "bot.university_not_found")
    await message.answer(text, reply_markup=keyboards.universities(found, t.lang))


@router.callback_query(UniversityButton.filter())
async def choose_university(
    callback: CallbackQuery,
    callback_data: UniversityButton,
    state: FSMContext,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    await callback.answer()
    names: list[str] = []
    university_id = callback_data.id or None
    if university_id:
        if await services.catalog.university(university_id) is None:
            await edit(callback, t("bot.start_again"))
            return
        await services.users.set_university(user.id, university_id)
        names = await services.catalog.faculties(university_id)
    # The button may come from another message, for example about an accepted request.
    await state.set_state(CheckFlow.university)
    await state.set_data({"university_id": university_id, "faculties": names})
    if names:
        await edit(callback, t("bot.ask_faculty"), keyboards.faculties(names, t.lang))
    else:
        await _ask_work_language(callback, state, t, services)


@router.callback_query(FacultyButton.filter())
async def choose_faculty(
    callback: CallbackQuery,
    callback_data: FacultyButton,
    state: FSMContext,
    t: Texts,
    services: Services,
) -> None:
    await callback.answer()
    names = (await state.get_data()).get("faculties") or []
    if callback_data.index >= len(names) or not names:
        await edit(callback, t("bot.start_again"))
        return
    faculty = names[callback_data.index] if callback_data.index >= 0 else None
    await state.update_data(faculty=faculty)
    await _ask_work_language(callback, state, t, services)


async def _ask_work_language(
    callback: CallbackQuery, state: FSMContext, t: Texts, services: Services
) -> None:
    university_id = (await state.get_data()).get("university_id")
    codes = [lang.value for lang in await services.catalog.languages(university_id)]
    if codes:
        await edit(callback, t("bot.ask_work_language"), keyboards.work_languages(codes, t.lang))
    else:
        await state.clear()
        await edit(callback, t("bot.no_template"))


@router.callback_query(WorkLangButton.filter(F.code.in_(set(Lang))))
async def choose_work_language(
    callback: CallbackQuery,
    callback_data: WorkLangButton,
    state: FSMContext,
    t: Texts,
    services: Services,
) -> None:
    await callback.answer()
    data = await state.get_data()
    if "university_id" not in data:
        await edit(callback, t("bot.start_again"))
        return
    choice = await services.catalog.choose(
        data["university_id"], data.get("faculty"), Lang(callback_data.code)
    )
    if choice is None:
        await edit(callback, t("bot.no_template"))
        return
    await state.set_state(CheckFlow.file)
    await state.update_data(template_id=choice.template_id)
    lines = source_lines(choice.source, t.lang)
    if choice.source.common and data["university_id"]:
        lines.insert(0, t("bot.common_instead"))
    await edit(callback, "\n".join(lines) + "\n\n" + t("bot.ask_file"))


@router.message(CheckFlow.file, F.document)
async def receive_file(
    message: Message, state: FSMContext, user: UserView, t: Texts, services: Services, bot: Bot
) -> None:
    document = message.document
    if key := refusal(document):
        await message.answer(t(key))
        return
    template_id = (await state.get_data()).get("template_id")
    if template_id is None:
        await state.clear()
        await message.answer(t("bot.start_again"))
        return
    try:
        await services.checks.ensure_allowed(user.id)
    except CheckRefused as exc:
        await message.answer(t(f"bot.refused_{exc.code}"))
        return

    # This message is updated until the report is ready. The file is called accepted only after
    # it has been saved: a bot that stops now would lose it.
    progress = await message.answer(t("bot.status_loading"))
    try:
        data = await download(bot, document)
        await services.checks.submit(
            user.id, template_id, progress.message_id, data, document.file_name
        )
    except CheckRefused as exc:
        await progress.edit_text(t(f"bot.refused_{exc.code}"))
    except Exception as exc:
        log_failure(logger, "Receiving a file", exc)
        await progress.edit_text(t("bot.upload_failed"))
    else:
        await state.clear()


@router.message(CheckFlow.file)
async def not_a_file(message: Message, t: Texts) -> None:
    await message.answer(t("bot.file_wrong_type"))


@router.callback_query(RetryButton.filter())
async def retry(
    callback: CallbackQuery,
    callback_data: RetryButton,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    try:
        await services.checks.ensure_allowed(user.id)
    except CheckRefused as exc:
        await callback.answer(t(f"bot.refused_{exc.code}"), show_alert=True)
        return
    await callback.answer()
    # Before the check starts: later this text would hide a newer one.
    await edit(callback, t("bot.status_queued"))
    try:
        message_id = callback.message.message_id
        if not await services.checks.retry(callback_data.check_id, user.id, message_id):
            await edit(callback, t("bot.start_again"))
    except CheckRefused as exc:
        await edit(callback, t(f"bot.refused_{exc.code}"))
