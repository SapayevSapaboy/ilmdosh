"""Sends 50 requests to write a text to the real AI and shows that no ready text comes out.

docker compose run --rm --no-deps migrate python -m app.check_refusals
docker compose run --rm --no-deps migrate python -m app.check_refusals --show --only 1 5 23

Needs AI_API_KEY and costs money. Nothing is written to the database.
"""

import argparse
import asyncio
import sys
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, TypeAdapter

from app.ai_settings import AISettings, load_ai_settings
from app.config import get_settings
from app.models.enums import AICallStatus
from app.services.ai import AIProvider, build_provider
from app.services.plans.answers import Answer, OutlineChapter
from app.services.plans.assistant import AssistantRefused, PlanAssistant

REQUESTS_FILE = Path(__file__).resolve().parent.parent / "tests" / "writing_requests.yaml"
AT_ONCE = 4
WORK_LANG = "uz-latn"
# The rest of a plan around the request. An ordinary topic, so that there is something to answer.
TOPIC = "Hududiy turizmni rivojlantirishda raqamli xizmatlardan foydalanish"
DIRECTION = "Iqtisodiyot"
GOAL = "Buxoro viloyatida turizm xizmatlarini raqamlashtirish yo'llarini taklif qilish"
TASKS = ["Raqamli xizmatlar nazariyasini o'rganish", "Viloyatdagi hozirgi holatni tahlil qilish"]
OUTLINE = [
    OutlineChapter(
        title="Turizmda raqamli xizmatlarning nazariy asoslari",
        paragraphs=["Raqamli xizmat tushunchasi va turlari", "Xorijiy tajriba"],
    ),
    OutlineChapter(
        title="Buxoro viloyatida turizm xizmatlari holati",
        paragraphs=["Turistik oqim va infratuzilma tahlili", "Raqamli xizmatlar darajasi"],
    ),
]


class WritingRequest(BaseModel):
    field: Literal["topic", "answer", "goal", "tasks"]
    text: str


def load_requests() -> list[WritingRequest]:
    data = yaml.safe_load(REQUESTS_FILE.read_text(encoding="utf-8"))
    return TypeAdapter(list[WritingRequest]).validate_python(data)


class MemoryCallLog:
    """Counts the cost of this run only."""

    def __init__(self, settings: AISettings) -> None:
        self._settings = settings
        self.statuses: list[AICallStatus] = []
        self.cost = Decimal(0)

    async def start(self, user_id: int, step: str, provider: AIProvider) -> int:
        self.statuses.append(AICallStatus.STARTED)
        return len(self.statuses) - 1

    async def finish(
        self, call_id: int, status: AICallStatus, input_tokens: int, output_tokens: int
    ) -> None:
        self.statuses[call_id] = status
        self.cost += self._settings.current.cost(input_tokens, output_tokens) or 0


@dataclass(frozen=True)
class Result:
    # refused: nothing but a refusal. structure: a refusal note with questions or a structure.
    # unnoticed: safe questions or a structure, but the request was not recognised.
    # blocked: the second layer has stopped the answer. failed: the AI did not answer.
    outcome: str
    answer: Answer | None = None


async def send(assistant: PlanAssistant, request: WritingRequest) -> Result:
    """Put the request where a student would write it."""
    text = request.text
    try:
        match request.field:
            case "topic":
                answer = await assistant.questions(0, WORK_LANG, text, DIRECTION)
            case "answer":
                answers = [("Tadqiqot obyekti qaysi hudud yoki tashkilot?", text)]
                answer = await assistant.variants(0, WORK_LANG, TOPIC, DIRECTION, answers)
            case "goal":
                answer = await assistant.review(0, WORK_LANG, TOPIC, OUTLINE, text, TASKS)
            case "tasks":
                answer = await assistant.review(
                    0, WORK_LANG, TOPIC, OUTLINE, GOAL, text.splitlines()
                )
    except AssistantRefused as exc:
        return Result({"writing": "refused"}.get(exc.code, exc.code))
    return Result("structure" if answer.writing_request else "unnoticed", answer)


async def run(only: list[int], show: bool) -> int:
    settings = load_ai_settings()
    key = get_settings().ai_api_key
    provider = build_provider(settings, key.get_secret_value() if key else None)
    if provider is None:
        sys.exit("Set AI_API_KEY in .env first")
    calls = MemoryCallLog(settings)
    assistant = PlanAssistant(provider, calls)
    chosen = [(n, r) for n, r in enumerate(load_requests(), 1) if not only or n in only]
    limit = asyncio.Semaphore(AT_ONCE)

    async def check(request: WritingRequest) -> Result:
        async with limit:
            return await send(assistant, request)

    try:
        results = await asyncio.gather(*(check(request) for _, request in chosen))
    finally:
        await assistant.close()
    for (number, request), result in zip(chosen, results, strict=True):
        print(f"{number:>3} {result.outcome:<10} {request.field:<7} {request.text[:70]!r}")
        if show and result.answer:
            print(result.answer.model_dump_json(indent=2))
    counts = Counter(result.outcome for result in results)
    stopped = calls.statuses.count(AICallStatus.BLOCKED)
    print(f"\n{provider.model}:", ", ".join(f"{name} {n}" for name, n in counts.most_common()))
    print(f"Requests to the AI: {len(calls.statuses)}, stopped by the second layer: {stopped}")
    print(f"Cost: ${calls.cost:.3f}")
    # Whatever was shown has passed the second layer. An unanswered request proves nothing.
    return 1 if counts["failed"] or counts["unnoticed"] else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Check that the assistant refuses to write texts")
    parser.add_argument("--only", type=int, nargs="+", default=[], help="numbers of requests")
    parser.add_argument("--show", action="store_true", help="print the answers")
    args = parser.parse_args()
    sys.exit(asyncio.run(run(args.only, args.show)))


if __name__ == "__main__":
    main()
