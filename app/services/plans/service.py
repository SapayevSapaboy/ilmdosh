"""The plan of a student from the topic to the document. Every step is kept in the database."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from app.db import Sessions
from app.models import Plan, Source
from app.models.enums import PlanStep
from app.repositories.plans import PlanRepository
from app.services.limits import utc_now
from app.services.plans.answers import Guide, OutlineChapter, ParagraphGuide, Review, VariantList
from app.services.plans.assistant import PlanAssistant
from app.services.plans.outline import Outline, parse_outline
from app.services.plans.sources import Found, SourceFinder, SourceUnavailable

PLANS_SHOWN = 5
# Short limits also keep a whole chapter from being pasted and sent to the AI.
TOPIC_LENGTH = range(10, 301)
DIRECTION_LENGTH = range(2, 201)
ANSWER_LENGTH = 600
GOAL_LENGTH = range(10, 601)
TASKS = range(2, 9)
TASK_LENGTH = 400
SEARCHES_AT_ONCE = 4
SEARCH_SECONDS = 50

S = PlanStep
WITH_OUTLINE = (S.OUTLINE, S.GOAL, S.REVIEW, S.READY)


class PlanRefused(Exception):
    """Codes: gone (deleted or already at another step), length, tasks."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class PlanView:
    id: int
    topic: str
    direction: str
    lang: str
    step: PlanStep
    questions: list[str]
    answers: dict[str, str]
    variants: VariantList | None
    outline: Outline
    version: int
    goal: str | None
    tasks: list[str]
    review: Review | None
    guide: list[ParagraphGuide]
    # A paragraph that is not here could not be searched. An empty list: nothing was found.
    sources: dict[str, list[Found]] = field(default_factory=dict)

    @property
    def next_question(self) -> int | None:
        left = [i for i in range(len(self.questions)) if str(i) not in self.answers]
        return left[0] if left else None


@dataclass(frozen=True)
class Outcome:
    plan: PlanView
    # The student has also asked to write a text. That part was refused.
    writing_request: bool = False
    # Paragraphs whose sources could not be searched now.
    unavailable: int = 0


class PlanService:
    def __init__(self, sessions: Sessions, assistant: PlanAssistant, finder: SourceFinder) -> None:
        self._sessions = sessions
        self._assistant = assistant
        self._finder = finder

    async def close(self) -> None:
        await self._assistant.close()
        await self._finder.close()

    async def create(self, user_id: int, topic: str, direction: str, lang: str) -> Outcome:
        topic, direction = _short(topic, TOPIC_LENGTH), _short(direction, DIRECTION_LENGTH)
        answer = await self._assistant.questions(user_id, lang, topic, direction)
        async with self._sessions.begin() as session:
            plan = Plan(
                user_id=user_id,
                topic=topic,
                direction=direction,
                lang=lang,
                step=S.ANSWERS,
                questions=answer.questions,
                answers={},
                variants=[],
                version=1,
            )
            await PlanRepository(session).add(plan)
            return Outcome(_view(plan, []), answer.writing_request)

    async def view(self, plan_id: int, user_id: int) -> PlanView | None:
        async with self._sessions() as session:
            repository = PlanRepository(session)
            plan = await repository.get(plan_id)
            if plan is None or plan.user_id != user_id:
                return None
            return _view(plan, await repository.sources(plan_id))

    async def plans(self, user_id: int) -> list[PlanView]:
        async with self._sessions() as session:
            found = await PlanRepository(session).of_user(user_id, PLANS_SHOWN)
            return [_view(plan, []) for plan in found]

    async def delete(self, plan_id: int, user_id: int) -> bool:
        async with self._sessions.begin() as session:
            repository = PlanRepository(session)
            plan = await repository.locked(plan_id)
            if plan is None or plan.user_id != user_id:
                return False
            await repository.remove(plan)
            return True

    async def answer(self, plan_id: int, user_id: int, index: int, text: str) -> PlanView:
        """An empty text skips the question."""
        text = " ".join(text.split())
        if len(text) > ANSWER_LENGTH:
            raise PlanRefused("length")
        async with self._changing(plan_id, user_id, S.ANSWERS) as (plan, _):
            if _view(plan, []).next_question != index:
                raise PlanRefused("gone")
            plan.answers = plan.answers | {str(index): text}
            return _view(plan, [])

    async def change_answer(self, plan_id: int, user_id: int, index: int, text: str) -> PlanView:
        """Correct an answer until a variant is chosen. An empty text takes the answer back."""
        text = " ".join(text.split())
        if len(text) > ANSWER_LENGTH:
            raise PlanRefused("length")
        async with self._changing(plan_id, user_id, S.ANSWERS, S.VARIANTS) as (plan, _):
            if str(index) not in plan.answers:
                raise PlanRefused("gone")
            plan.answers = plan.answers | {str(index): text}
            if plan.step == S.VARIANTS:
                # They were made for the old answer, and so were their buttons.
                plan.variants, plan.step = [], S.ANSWERS
                plan.version += 1
            return _view(plan, [])

    async def propose(self, plan_id: int, user_id: int, version: int) -> Outcome:
        """Three variants, or three others when the first ones did not suit."""
        plan = await self._at(plan_id, user_id, S.ANSWERS, S.VARIANTS)
        if plan.next_question is not None or plan.version != version:
            raise PlanRefused("gone")
        answers = [
            (question, answer)
            for i, question in enumerate(plan.questions)
            if (answer := plan.answers[str(i)])
        ]
        answer = await self._assistant.variants(
            user_id, plan.lang, plan.topic, plan.direction, answers
        )
        async with self._changing(plan_id, user_id, S.ANSWERS, S.VARIANTS) as (row, _):
            row.variants = [variant.model_dump() for variant in answer.variants]
            row.version += 1
            row.step = S.VARIANTS
            return Outcome(_view(row, []), answer.writing_request)

    async def choose(self, plan_id: int, user_id: int, index: int, version: int) -> PlanView:
        async with self._changing(plan_id, user_id, S.VARIANTS, S.OUTLINE) as (plan, _):
            if plan.version != version or not 0 <= index < len(plan.variants):
                raise PlanRefused("gone")
            plan.selected, plan.step = index, S.OUTLINE
            plan.outline = plan.variants[index]["chapters"]
            return _view(plan, [])

    async def edit(self, plan_id: int, user_id: int, text: str) -> PlanView:
        """Replace the plan by the text of the student. Raises OutlineError."""
        outline = parse_outline(text)
        async with self._changing(plan_id, user_id, *WITH_OUTLINE) as (plan, repository):
            await _forget_later_steps(plan, repository)
            plan.outline = [chapter.model_dump() for chapter in outline]
            plan.version += 1
            plan.step = S.OUTLINE
            return _view(plan, [])

    async def accept(self, plan_id: int, user_id: int, version: int) -> PlanView:
        """The plan suits the student, so the goal is next. Also starts the goal anew."""
        async with self._changing(plan_id, user_id, *WITH_OUTLINE) as (plan, repository):
            if plan.version != version:
                raise PlanRefused("gone")
            await _forget_later_steps(plan, repository)
            plan.step = S.GOAL
            return _view(plan, [])

    async def set_goal(self, plan_id: int, user_id: int, text: str) -> PlanView:
        text = _short(text, GOAL_LENGTH)
        async with self._changing(plan_id, user_id, S.GOAL) as (plan, _):
            plan.goal = text
            return _view(plan, [])

    async def set_tasks(self, plan_id: int, user_id: int, text: str) -> PlanView:
        tasks = split_tasks(text)
        async with self._changing(plan_id, user_id, S.GOAL) as (plan, _):
            if plan.goal is None:
                raise PlanRefused("gone")
            plan.tasks = tasks
            return _view(plan, [])

    async def review(self, plan_id: int, user_id: int) -> Outcome:
        """Check the goal and the tasks that the student has written."""
        plan = await self._at(plan_id, user_id, S.GOAL)
        if not plan.goal or not plan.tasks:
            raise PlanRefused("gone")
        answer = await self._assistant.review(
            user_id, plan.lang, plan.topic, plan.outline, plan.goal, plan.tasks
        )
        async with self._changing(plan_id, user_id, S.GOAL) as (row, _):
            row.review, row.step = answer.model_dump(), S.REVIEW
            return Outcome(_view(row, []), answer.writing_request)

    async def finish(self, plan_id: int, user_id: int) -> Outcome:
        """Questions and evidence for every paragraph, with sources from the catalogues."""
        plan = await self._at(plan_id, user_id, S.REVIEW)
        answer = await self._assistant.guide(
            user_id, plan.lang, plan.topic, plan.outline, plan.goal, plan.tasks
        )
        found = await self._search(answer)
        async with self._changing(plan_id, user_id, S.REVIEW) as (row, repository):
            rows = _source_rows(plan_id, found)
            await repository.replace_sources(plan_id, rows)
            row.guide = [
                paragraph.model_dump() | {"searched": found[paragraph.number] is not None}
                for paragraph in answer.paragraphs
            ]
            row.step = S.READY
            view = _view(row, rows)
        unavailable = sum(sources is None for sources in found.values())
        return Outcome(view, answer.writing_request, unavailable)

    async def search_again(self, plan_id: int, user_id: int) -> Outcome:
        """Repeat the search for the paragraphs that were not searched."""
        plan = await self._at(plan_id, user_id, S.READY)
        missed = [p for p in plan.guide if p.number not in plan.sources]
        found = await self._search(Guide(writing_request=False, paragraphs=missed))

        def searched(number: str) -> bool:
            return found.get(number) is not None

        async with self._changing(plan_id, user_id, S.READY) as (row, repository):
            await repository.add_sources(_source_rows(plan_id, found))
            row.guide = [
                paragraph | {"searched": paragraph["searched"] or searched(paragraph["number"])}
                for paragraph in row.guide
            ]
            view = _view(row, await repository.sources(plan_id))
        return Outcome(view, unavailable=sum(sources is None for sources in found.values()))

    async def _search(self, guide: Guide) -> dict[str, list[Found] | None]:
        limit = asyncio.Semaphore(SEARCHES_AT_ONCE)

        async def search(paragraph: ParagraphGuide) -> list[Found] | None:
            async with limit:
                try:
                    return await self._finder.find(paragraph.search_queries)
                except SourceUnavailable:
                    return None

        if not guide.paragraphs:
            return {}
        tasks = {p.number: asyncio.create_task(search(p)) for p in guide.paragraphs}
        try:
            finished, _ = await asyncio.wait(tasks.values(), timeout=SEARCH_SECONDS)
            return {
                number: task.result() if task in finished else None
                for number, task in tasks.items()
            }
        finally:
            for task in tasks.values():
                task.cancel()

    async def _at(self, plan_id: int, user_id: int, *steps: PlanStep) -> PlanView:
        plan = await self.view(plan_id, user_id)
        if plan is None or plan.step not in steps:
            raise PlanRefused("gone")
        return plan

    @asynccontextmanager
    async def _changing(
        self, plan_id: int, user_id: int, *steps: PlanStep
    ) -> AsyncIterator[tuple[Plan, PlanRepository]]:
        """The locked plan, if it belongs to the user and is at one of the steps."""
        async with self._sessions.begin() as session:
            repository = PlanRepository(session)
            plan = await repository.locked(plan_id)
            if plan is None or plan.user_id != user_id or plan.step not in steps:
                raise PlanRefused("gone")
            yield plan, repository


async def _forget_later_steps(plan: Plan, repository: PlanRepository) -> None:
    """What was made for the old plan does not fit the new one."""
    plan.goal = plan.tasks = plan.review = plan.guide = None
    await repository.replace_sources(plan.id, [])


def split_tasks(text: str) -> list[str]:
    """One task per line. Numbers and dashes in front are dropped."""
    lines = [line.strip().lstrip("0123456789.)-–—•* \t") for line in text.splitlines()]
    tasks = [line for line in lines if line]
    if len(tasks) not in TASKS:
        raise PlanRefused("tasks")
    if any(len(task) > TASK_LENGTH for task in tasks):
        raise PlanRefused("length")
    return tasks


def _short(text: str, allowed: range) -> str:
    text = " ".join(text.split())
    if len(text) not in allowed:
        raise PlanRefused("length")
    return text


def _source_rows(plan_id: int, found: dict[str, list[Found] | None]) -> list[Source]:
    now = utc_now()
    return [
        Source(
            plan_id=plan_id,
            paragraph=number,
            title=source.title,
            authors=source.authors,
            year=source.year,
            journal=source.journal,
            doi=source.doi,
            url=source.url,
            origin=source.origin,
            verified_at=now,
        )
        for number, sources in found.items()
        for source in sources or []
    ]


def _view(plan: Plan, rows: list[Source]) -> PlanView:
    guide: list[dict[str, Any]] = plan.guide or []
    sources: dict[str, list[Found]] = {p["number"]: [] for p in guide if p["searched"]}
    for row in rows:
        sources.setdefault(row.paragraph, []).append(
            Found(row.title, row.authors or "", row.year, row.journal, row.doi, row.url, row.origin)
        )
    variants = None
    if plan.variants:
        variants = VariantList(writing_request=False, variants=plan.variants)
    return PlanView(
        id=plan.id,
        topic=plan.topic,
        direction=plan.direction,
        lang=plan.lang,
        step=PlanStep(plan.step),
        questions=plan.questions,
        answers=plan.answers,
        variants=variants,
        outline=[OutlineChapter.model_validate(chapter) for chapter in plan.outline or []],
        version=plan.version,
        goal=plan.goal,
        tasks=plan.tasks or [],
        review=Review.model_validate(plan.review) if plan.review else None,
        guide=[
            ParagraphGuide.model_validate({k: v for k, v in p.items() if k != "searched"})
            for p in guide
        ],
        sources=sources,
    )
