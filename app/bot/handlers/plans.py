"""The plan of a work: topic, questions, variants, changes, goal and tasks, then the document.

Every step is in the database, so an unfinished plan can be continued at any time.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardMarkup, Message

from app.bot import keyboards, plan_messages
from app.bot.context import Services, Texts, edit
from app.bot.keyboards import NewPlanButton, ParagraphButton, PlanButton, PlanLangButton
from app.logs import log_failure
from app.models.enums import PlanStep
from app.services.plans.assistant import AssistantRefused
from app.services.plans.document import plan_file
from app.services.plans.outline import OutlineError
from app.services.plans.prompts import LANGUAGES
from app.services.plans.service import (
    ANSWER_LENGTH,
    DIRECTION_LENGTH,
    TOPIC_LENGTH,
    Outcome,
    PlanRefused,
    PlanView,
)
from app.services.users import UserView
from docengine.template import Lang

logger = logging.getLogger(__name__)
# While an answer may still be corrected.
CHANGEABLE = (PlanStep.ANSWERS, PlanStep.VARIANTS)
# The button of the menu must work in any dialogue, and other buttons of the menu in this one.
menu, router = Router(), Router()


class PlanFlow(StatesGroup):
    topic = State()
    direction = State()
    language = State()
    # From here the plan is in the database and the state keeps its number.
    answer = State()
    # The number of the question is kept too.
    change = State()
    outline = State()
    goal = State()
    tasks = State()


@dataclass(frozen=True)
class Dialogue:
    """What every step needs to answer the student."""

    message: Message
    state: FSMContext
    user: UserView
    t: Texts
    services: Services

    async def wait_for(self, step: State, plan_id: int) -> None:
        await self.state.set_state(step)
        await self.state.set_data({"plan_id": plan_id})

    async def send(self, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
        *first, last = plan_messages.split(text)
        for part in first:
            await self.message.answer(part)
        await self.message.answer(last, reply_markup=markup)


@menu.message(F.text.in_(keyboards.menu_texts("plan")))
async def open_plans(
    message: Message, state: FSMContext, user: UserView, t: Texts, services: Services
) -> None:
    await state.clear()
    if services.plans is None:
        await message.answer(t("bot.plan_not_ready"))
        return
    plans = await services.plans.plans(user.id)
    if plans:
        text = plan_messages.plans_text(plans, t.lang)
        await message.answer(text, reply_markup=keyboards.plans(plans, t.lang))
    else:
        await _ask_topic(message, state, t)


@router.callback_query(NewPlanButton.filter())
async def new_plan(callback: CallbackQuery, state: FSMContext, t: Texts) -> None:
    await callback.answer()
    await state.clear()
    await _ask_topic(callback.message, state, t)


async def _ask_topic(message: Message, state: FSMContext, t: Texts) -> None:
    await state.set_state(PlanFlow.topic)
    await message.answer(t("bot.plan_start") + "\n\n" + t("bot.plan_ask_topic"))


@router.message(StateFilter(PlanFlow), ~F.text)
async def not_a_text(message: Message, t: Texts) -> None:
    """Files never reach the assistant."""
    await message.answer(t("bot.plan_no_files"))


def _length(text: str) -> int:
    return len(" ".join(text.split()))


@router.message(PlanFlow.topic)
async def receive_topic(message: Message, state: FSMContext, t: Texts) -> None:
    if _length(message.text) not in TOPIC_LENGTH:
        await message.answer(t("bot.plan_topic_length"))
        return
    await state.update_data(topic=message.text)
    await state.set_state(PlanFlow.direction)
    await message.answer(t("bot.plan_ask_direction"))


@router.message(PlanFlow.direction)
async def receive_direction(message: Message, state: FSMContext, t: Texts) -> None:
    if _length(message.text) not in DIRECTION_LENGTH:
        await message.answer(t("bot.plan_direction_length"))
        return
    await state.update_data(direction=message.text)
    await state.set_state(PlanFlow.language)
    await _ask_language(message, t)


@router.message(PlanFlow.language)
async def _ask_language(message: Message, t: Texts) -> None:
    markup = keyboards.plan_languages(list(LANGUAGES), t.lang)
    await message.answer(t("bot.plan_ask_language"), reply_markup=markup)


@router.callback_query(PlanFlow.language, PlanLangButton.filter(F.code.in_(LANGUAGES)))
async def create(
    callback: CallbackQuery,
    callback_data: PlanLangButton,
    state: FSMContext,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    await callback.answer()
    data = await state.get_data()
    # After a failure the same buttons try again.
    again = keyboards.plan_languages(list(LANGUAGES), t.lang)
    await _think(
        Dialogue(callback.message, state, user, t, services),
        lambda: services.plans.create(
            user.id, data["topic"], data["direction"], callback_data.code
        ),
        again,
    )


@router.callback_query(PlanButton.filter())
async def press(
    callback: CallbackQuery,
    callback_data: PlanButton,
    state: FSMContext,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    plans = services.plans
    plan = await plans.view(callback_data.plan_id, user.id) if plans else None
    if plan is None:
        await callback.answer(t("bot.plan_gone"), show_alert=True)
        return
    await callback.answer()
    dialogue = Dialogue(callback.message, state, user, t, services)
    version, index = callback_data.version, callback_data.index
    try:
        match callback_data.action:
            case "open":
                await _show(dialogue, plan)
            case "ask":
                text = t("bot.plan_ask_delete", topic=plan_messages.short(plan.topic))
                await dialogue.send(text, keyboards.confirm_delete_plan(plan, t.lang))
            case "keep":
                await edit(callback, t("bot.plan_kept"))
            case "delete":
                await plans.delete(plan.id, user.id)
                await state.clear()
                await edit(callback, t("bot.plan_deleted"))
            case "skip":
                await _after_answer(dialogue, await plans.answer(plan.id, user.id, index, ""))
            case "answers":
                await _show_answers(dialogue, plan)
            case "change":
                if plan.step not in CHANGEABLE or str(index) not in plan.answers:
                    raise PlanRefused("gone")
                await dialogue.wait_for(PlanFlow.change, plan.id)
                await state.update_data(index=index)
                text = plan_messages.change_text(plan, index, t.lang)
                await dialogue.send(text, keyboards.change_answer(plan, index, t.lang))
            case "clear":
                if plan.version != version:
                    raise PlanRefused("gone")
                await _show_answers(
                    dialogue, await plans.change_answer(plan.id, user.id, index, "")
                )
            case "propose" | "review" | "finish" | "search":
                await _run(dialogue, plan.id, callback_data.action, version)
            case "choose":
                await _show(dialogue, await plans.choose(plan.id, user.id, index, version))
            case "accept":
                await _show(dialogue, await plans.accept(plan.id, user.id, version))
            case "edit":
                if not plan.outline:
                    raise PlanRefused("gone")
                await dialogue.wait_for(PlanFlow.outline, plan.id)
                await dialogue.send(plan_messages.outline(plan.outline, plan.lang))
                await dialogue.send(t("bot.plan_edit_help"))
            case "file":
                await _send_file(dialogue, plan)
    except PlanRefused:
        await dialogue.send(t("bot.plan_old_button"))


@router.callback_query(ParagraphButton.filter())
async def show_paragraph(
    callback: CallbackQuery,
    callback_data: ParagraphButton,
    state: FSMContext,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    plan = await services.plans.view(callback_data.plan_id, user.id) if services.plans else None
    number = f"{callback_data.chapter}.{callback_data.index}"
    if plan is None or number not in {guide.number for guide in plan.guide}:
        await callback.answer(t("bot.plan_gone"), show_alert=True)
        return
    await callback.answer()
    dialogue = Dialogue(callback.message, state, user, t, services)
    await dialogue.send(plan_messages.paragraph_text(plan, number))


@router.message(StateFilter(PlanFlow))
async def receive_text(
    message: Message, state: FSMContext, user: UserView, t: Texts, services: Services
) -> None:
    """An answer, a corrected plan, the goal or the tasks."""
    dialogue = Dialogue(message, state, user, t, services)
    plans, step = services.plans, await state.get_state()
    plan_id = (await state.get_data()).get("plan_id", 0)
    try:
        if plans is None:
            raise PlanRefused("gone")
        if step == PlanFlow.answer.state:
            plan = await plans.view(plan_id, user.id)
            if plan is None or plan.next_question is None:
                raise PlanRefused("gone")
            plan = await plans.answer(plan_id, user.id, plan.next_question, message.text)
            await _after_answer(dialogue, plan)
        elif step == PlanFlow.change.state:
            index = (await state.get_data())["index"]
            await _show_answers(
                dialogue, await plans.change_answer(plan_id, user.id, index, message.text)
            )
        elif step == PlanFlow.outline.state:
            await _show(dialogue, await plans.edit(plan_id, user.id, message.text))
        elif step == PlanFlow.goal.state:
            await _show(dialogue, await plans.set_goal(plan_id, user.id, message.text))
        else:
            plan = await plans.set_tasks(plan_id, user.id, message.text)
            await _run(dialogue, plan_id, "review", plan.version)
    except OutlineError as exc:
        await message.answer(t(f"bot.plan_outline_{exc.code}"))
    except PlanRefused as exc:
        if exc.code == "gone":
            await state.clear()
            await message.answer(t("bot.plan_gone"))
        elif exc.code == "tasks":
            await message.answer(t("bot.plan_tasks_count"))
        else:
            name = step.rsplit(":", 1)[-1].replace("change", "answer")
            await message.answer(t(f"bot.plan_{name}_length", limit=ANSWER_LENGTH))


async def _show_answers(dialogue: Dialogue, plan: PlanView) -> None:
    if plan.step not in CHANGEABLE or not plan.answers:
        raise PlanRefused("gone")
    # A text typed under the list must not replace the answer that was open before it.
    if plan.next_question is None:
        await dialogue.state.clear()
    else:
        await dialogue.wait_for(PlanFlow.answer, plan.id)
    lang = dialogue.t.lang
    await dialogue.send(plan_messages.answers_text(plan, lang), keyboards.plan_answers(plan, lang))


async def _after_answer(dialogue: Dialogue, plan: PlanView) -> None:
    if plan.next_question is None:
        await _run(dialogue, plan.id, "propose", plan.version)
    else:
        await _show(dialogue, plan)


async def _run(dialogue: Dialogue, plan_id: int, action: str, version: int) -> None:
    """A step of an existing plan that needs the AI or the catalogues."""
    plans, user_id = dialogue.services.plans, dialogue.user.id
    work = {
        "propose": lambda: plans.propose(plan_id, user_id, version),
        "review": lambda: plans.review(plan_id, user_id),
        "finish": lambda: plans.finish(plan_id, user_id),
        "search": lambda: plans.search_again(plan_id, user_id),
    }[action]
    button = PlanButton(action=action, plan_id=plan_id, version=version)
    ends = action in ("finish", "search")
    wait = "bot.plan_wait_sources" if ends else "bot.plan_wait"
    plan = await _think(dialogue, work, keyboards.plan_again(button, dialogue.t.lang), wait)
    if plan and ends:
        await _send_file(dialogue, plan)


async def _think(
    dialogue: Dialogue,
    work: Callable[[], Awaitable[Outcome]],
    again: InlineKeyboardMarkup,
    wait: str = "bot.plan_wait",
) -> PlanView | None:
    """Show that something is going on, then the result or the reason why there is none."""
    t = dialogue.t
    progress = await dialogue.message.answer(t(wait))
    try:
        outcome = await work()
    except AssistantRefused as exc:
        markup = None if exc.code in ("limit", "writing") else again
        await progress.edit_text(t(f"bot.plan_refused_{exc.code}"), reply_markup=markup)
        return None
    except PlanRefused:
        await progress.edit_text(t("bot.plan_old_button"))
        return None
    except Exception as exc:
        log_failure(logger, "Plan assistant", exc)
        await progress.edit_text(t("bot.error"), reply_markup=again)
        return None
    try:
        await progress.delete()
    except TelegramAPIError as exc:
        log_failure(logger, "Removing a progress message", exc)
    if outcome.writing_request:
        await dialogue.send(t("bot.plan_no_writing"))
    await _show(dialogue, outcome.plan)
    return outcome.plan


async def _send_file(dialogue: Dialogue, plan: PlanView) -> None:
    if plan.step != PlanStep.READY:
        raise PlanRefused("gone")
    t = dialogue.t
    catalog = dialogue.services.catalog
    layout = await catalog.layout(dialogue.user.university_id, Lang(plan.lang))
    if layout.source is None:
        caption = t("bot.plan_file_common")
        if await catalog.university_matters():
            caption += " " + t("bot.plan_file_choose")
    else:
        caption = t("bot.plan_file_university", university=layout.source.university)
        if not layout.source.approved:
            caption += "\n\n⚠️ " + t("report.note_draft")
    file = BufferedInputFile(plan_file(plan, layout.config), t("bot.plan_file"))
    await dialogue.message.answer_document(file, caption=caption)


async def _show(dialogue: Dialogue, plan: PlanView) -> None:
    """Show the step where the plan is, and wait for what it needs."""
    t, lang = dialogue.t, dialogue.t.lang
    match plan.step:
        case PlanStep.ANSWERS:
            index = plan.next_question
            if index is None:
                await dialogue.state.clear()
                await dialogue.send(t("bot.plan_all_answered"), keyboards.propose(plan, lang))
                return
            await dialogue.wait_for(PlanFlow.answer, plan.id)
            if index == 0:
                await dialogue.send(t("bot.plan_questions", total=len(plan.questions)))
            text = plan_messages.question_text(plan, index, lang)
            await dialogue.send(text, keyboards.skip(plan, index, lang))
        case PlanStep.VARIANTS:
            await dialogue.state.clear()
            for index in range(len(plan.variants.variants)):
                text = plan_messages.variant_text(plan, index, lang)
                await dialogue.send(text, keyboards.choose_variant(plan, index, lang))
            await dialogue.send(t("bot.plan_choose"), keyboards.other_variants(plan, lang))
        case PlanStep.OUTLINE:
            # A corrected plan may be sent at once, without a button.
            await dialogue.wait_for(PlanFlow.outline, plan.id)
            await dialogue.send(plan_messages.outline(plan.outline, plan.lang))
            await dialogue.send(t("bot.plan_outline"), keyboards.accept_outline(plan, lang))
        case PlanStep.GOAL if plan.goal is None:
            await dialogue.wait_for(PlanFlow.goal, plan.id)
            await dialogue.send(t("bot.plan_ask_goal"))
        case PlanStep.GOAL:
            await dialogue.wait_for(PlanFlow.tasks, plan.id)
            await dialogue.send(t("bot.plan_ask_tasks"))
        case PlanStep.REVIEW:
            await dialogue.state.clear()
            text = plan_messages.review_text(plan, lang)
            await dialogue.send(text, keyboards.after_review(plan, lang))
        case PlanStep.READY:
            await dialogue.state.clear()
            await dialogue.send(
                plan_messages.ready_text(plan, lang), keyboards.ready_plan(plan, lang)
            )
