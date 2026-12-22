"""Asks the AI: the daily limit, the cost, the schema and the boundary are all enforced here."""

import asyncio
import json
import logging
import re
from collections.abc import Callable
from typing import Any, Protocol

from pydantic import ValidationError

from app.ai_settings import AISettings
from app.db import Sessions
from app.models import AICall
from app.models.enums import AICallStatus
from app.repositories.plans import PlanRepository
from app.services.ai import AIError, AIProvider
from app.services.limits import day_start, today
from app.services.plans import guard, prompts
from app.services.plans.answers import Answer, Guide, QuestionList, Review, VariantList
from app.services.plans.outline import Outline, paragraph_numbers

logger = logging.getLogger(__name__)

ATTEMPTS = 2
# Both attempts together. The student waits, and the bot keeps their other messages waiting.
TOTAL_SECONDS = 220
# Seconds before each new request to a service that is busy. Together they are longer than a
# minute, since the free plans of the providers count requests by the minute.
BUSY_PAUSES = (5, 20, 40)
# What identifies a person has no use in a plan.
_PERSONAL = re.compile(
    r"[\w.+-]+@[\w-]+\.[\w.]+|(?:https?://)?t\.me/\S+|(?<!\w)@\w{4,}"
    r"|(?<!\w)\+?(?:\d[ ()-]{0,2}){9,}"
)


class AssistantRefused(Exception):
    """Codes: limit (of the day), failed (the AI is unavailable), blocked, writing."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class CallLog(Protocol):
    async def start(self, user_id: int, step: str, provider: AIProvider) -> int:
        """Raises AssistantRefused when the limit of the day is used up."""
        ...

    async def finish(
        self, call_id: int, status: AICallStatus, input_tokens: int, output_tokens: int
    ) -> None: ...


class DatabaseCallLog:
    """The daily limit of a user and the cost of every request."""

    def __init__(self, sessions: Sessions, settings: AISettings) -> None:
        self._sessions = sessions
        self._settings = settings

    async def start(self, user_id: int, step: str, provider: AIProvider) -> int:
        async with self._sessions.begin() as session:
            repository = PlanRepository(session)
            await repository.lock_user(user_id)
            if (
                await repository.calls_since(user_id, day_start(today()))
                >= self._settings.daily_requests
            ):
                raise AssistantRefused("limit")
            call = AICall(
                user_id=user_id,
                step=step,
                provider=provider.name,
                model=provider.model,
                status=AICallStatus.STARTED,
            )
            await repository.add(call)
            return call.id

    async def finish(
        self, call_id: int, status: AICallStatus, input_tokens: int, output_tokens: int
    ) -> None:
        async with self._sessions.begin() as session:
            call = await PlanRepository(session).call(call_id)
            call.status = status
            call.input_tokens, call.output_tokens = input_tokens, output_tokens
            call.cost_usd = self._settings.current.cost(input_tokens, output_tokens)


class PlanAssistant:
    def __init__(
        self, provider: AIProvider, calls: CallLog, pauses: tuple[float, ...] = BUSY_PAUSES
    ) -> None:
        self._provider = provider
        self._calls = calls
        self._pauses = pauses

    async def close(self) -> None:
        await self._provider.close()

    async def questions(self, user_id: int, lang: str, topic: str, direction: str) -> QuestionList:
        data = {"topic": topic, "direction": direction}
        return await self._ask(
            user_id, "questions", prompts.QUESTIONS, lang, data, QuestionList, guard.check_questions
        )

    async def variants(
        self, user_id: int, lang: str, topic: str, direction: str, answers: list[tuple[str, str]]
    ) -> VariantList:
        data = {
            "topic": topic,
            "direction": direction,
            "answers": [{"question": question, "answer": answer} for question, answer in answers],
        }
        return await self._ask(
            user_id, "variants", prompts.VARIANTS, lang, data, VariantList, guard.check_variants
        )

    async def review(
        self, user_id: int, lang: str, topic: str, outline: Outline, goal: str, tasks: list[str]
    ) -> Review:
        data = {
            "topic": topic,
            "plan": _numbered(outline),
            "goal": goal,
            "tasks": [{"number": n, "task": task} for n, task in enumerate(tasks, 1)],
        }

        def check(answer: Review) -> None:
            guard.check_review(answer, outline, goal, tasks)

        return await self._ask(user_id, "review", prompts.REVIEW, lang, data, Review, check)

    async def guide(
        self, user_id: int, lang: str, topic: str, outline: Outline, goal: str, tasks: list[str]
    ) -> Guide:
        data = {"topic": topic, "plan": _numbered(outline), "goal": goal, "tasks": tasks}

        def check(answer: Guide) -> None:
            guard.check_guide(answer, outline)

        return await self._ask(user_id, "guide", prompts.GUIDE, lang, data, Guide, check)

    async def _ask[T: Answer](
        self,
        user_id: int,
        step: str,
        task: str,
        lang: str,
        data: dict[str, Any],
        shape: type[T],
        check: Callable[[T], None],
    ) -> T:
        try:
            async with asyncio.timeout(TOTAL_SECONDS):
                return await self._attempts(user_id, step, task, lang, data, shape, check)
        except TimeoutError:
            logger.error("AI request for %s has taken too long", step)
            raise AssistantRefused("failed") from None

    async def _attempts[T: Answer](
        self,
        user_id: int,
        step: str,
        task: str,
        lang: str,
        data: dict[str, Any],
        shape: type[T],
        check: Callable[[T], None],
    ) -> T:
        message = json.dumps(_clean(data), ensure_ascii=False)
        schema = shape.model_json_schema()
        rejected, pauses = 0, iter(self._pauses)
        while rejected < ATTEMPTS:
            call_id = await self._calls.start(user_id, step, self._provider)
            system = prompts.system_prompt(task, lang, retry=rejected > 0)
            pause = None
            status, used = AICallStatus.FAILED, (0, 0)
            try:
                completion = await self._provider.complete(system, message, schema)
                used = completion.input_tokens, completion.output_tokens
                status = AICallStatus.BLOCKED
                answer = shape.model_validate_json(completion.text)
                if answer.writing_request and _is_empty(answer):
                    status = AICallStatus.REFUSED
                    raise AssistantRefused("writing")
                check(answer)
                status = AICallStatus.DONE
                return answer
            except AIError as exc:
                used = exc.input_tokens, exc.output_tokens
                pause = next(pauses, None) if exc.is_temporary else None
                if pause is None:
                    logger.error("AI request %s failed: %s", call_id, exc.code)
                    raise AssistantRefused("failed") from None
                logger.warning("AI request %s will be repeated: %s", call_id, exc.code)
            except ValidationError:
                rejected += 1
                logger.warning("AI answer %s does not follow the schema", call_id)
            except guard.UnsafeAnswer as exc:
                rejected += 1
                # The text itself is never logged.
                logger.warning("AI answer %s was blocked: %s", call_id, exc.code)
            finally:
                await self._calls.finish(call_id, status, *used)
            if pause is not None:
                await asyncio.sleep(pause)
        raise AssistantRefused("blocked")


def _numbered(outline: Outline) -> list[dict[str, Any]]:
    numbers = iter(paragraph_numbers(outline))
    return [
        {
            "chapter": chapter.title,
            "paragraphs": [{"number": next(numbers), "title": p} for p in chapter.paragraphs],
        }
        for chapter in outline
    ]


def _clean(value: Any) -> Any:
    """Remove addresses, telephone numbers and user names that the student may have typed."""
    if isinstance(value, str):
        return _PERSONAL.sub("[...]", value)
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value


def _is_empty(answer: Answer) -> bool:
    """The topic itself was a request to write something, so there is nothing to plan."""
    return not any(isinstance(value, list) and value for _, value in answer)
