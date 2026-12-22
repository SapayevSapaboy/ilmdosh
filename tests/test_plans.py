"""The plan assistant without the dialogue: the AI, the limit, the sources, the steps, the file."""

import asyncio
import io
import json
import os
from decimal import Decimal

import httpx
import httpx2
import pytest
from docx import Document
from docx.shared import Mm, Pt
from sqlalchemy import text

from app.ai_settings import AISettings, load_ai_settings
from app.services.ai import AIError, Completion, build_provider
from app.services.ai.anthropic import AnthropicProvider
from app.services.ai.openai import OpenAIProvider
from app.services.plans import assistant as assistant_module
from app.services.plans import service as service_module
from app.services.plans.answers import QuestionList
from app.services.plans.assistant import AssistantRefused
from app.services.plans.document import plan_file
from app.services.plans.outline import OutlineError, outline_text, parse_outline
from app.services.plans.service import PlanRefused, split_tasks
from app.services.plans.sources import Found, SourceFinder, SourceUnavailable
from docengine.checker import check_document
from docengine.template import TemplateConfig
from tests.fakes import world
from tests.plans import (
    NUMBERS,
    TOPIC,
    Catalogues,
    FakeProvider,
    down,
    plan_service,
    questions,
    record,
)
from tests.thesis import config

GOAL = "Turizm xizmatlarini raqamlashtirish yo'llarini taklif qilish"
TASKS = "1. Nazariyani o'rganish\n2) Holatni tahlil qilish\n\n- Taklif ishlab chiqish"


# Providers

SCHEMA = QuestionList.model_json_schema()


def claude_answer(**changes) -> dict:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [
            {"type": "thinking", "thinking": "", "signature": "s"},
            {"type": "text", "text": '{"a": 1}'},
        ],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 100, "output_tokens": 20},
    } | changes


def claude(status: int, body: dict) -> tuple[AnthropicProvider, list]:
    seen = []

    def answer(request):
        seen.append(json.loads(request.content))
        return httpx2.Response(status, json=body)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(answer))
    return AnthropicProvider("claude-opus-5-5", "key", "medium", client), seen


async def test_claude_gets_the_schema_and_only_the_data():
    provider, seen = claude(200, claude_answer())
    completion = await provider.complete("rules", '{"topic": "x"}', SCHEMA)
    assert completion == Completion('{"a": 1}', 100, 20)
    [body] = seen
    assert body["system"] == "rules"
    assert body["messages"] == [{"role": "user", "content": '{"topic": "x"}'}]
    assert body["output_config"]["format"] == {"type": "json_schema", "schema": SCHEMA}
    assert "metadata" not in body
    await provider.close()


@pytest.mark.parametrize(
    ("status", "body", "code", "tokens"),
    [
        (200, claude_answer(stop_reason="refusal", content=[]), "stop_refusal", 20),
        (200, claude_answer(stop_reason="max_tokens"), "stop_max_tokens", 20),
        (401, {"type": "error", "error": {"type": "x", "message": "key"}}, "status_401", 0),
    ],
)
async def test_claude_failures_have_a_code(status, body, code, tokens):
    provider, _ = claude(status, body)
    with pytest.raises(AIError) as failed:
        await provider.complete("rules", "{}", SCHEMA)
    assert (failed.value.code, failed.value.output_tokens) == (code, tokens)


def openai(*responses) -> tuple[OpenAIProvider, list]:
    seen, left = [], list(responses)

    def answer(request):
        seen.append(request)
        return left.pop(0)

    transport = httpx.MockTransport(answer)
    return OpenAIProvider("model", "key", "https://ai.test/v1/", transport), seen


async def test_openai_shape_and_failures():
    good = {
        "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3},
    }
    refused = {"choices": [{"message": {"content": None}, "finish_reason": "stop"}]}
    provider, seen = openai(
        httpx.Response(200, json=good),
        httpx.Response(200, json=refused),
        httpx.Response(500),
        httpx.Response(200, text="not json"),
    )
    completion = await provider.complete("rules", "data", SCHEMA)
    assert completion == Completion("{}", 7, 3)
    body = json.loads(seen[0].content)
    assert str(seen[0].url) == "https://ai.test/v1/chat/completions"
    assert [m["content"] for m in body["messages"]] == ["rules", "data"]
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    for code in ("stop", "status_500", "bad_answer"):
        with pytest.raises(AIError) as failed:
            await provider.complete("rules", "data", SCHEMA)
        assert failed.value.code == code


def test_provider_is_chosen_in_the_settings():
    data = load_ai_settings().model_dump() | {"provider": "anthropic"}
    settings = AISettings.model_validate(data)
    assert build_provider(settings, None) is None
    assert isinstance(build_provider(settings, "key"), AnthropicProvider)
    data["provider"] = "openai"
    data["providers"]["openai"]["model"] = None
    with pytest.raises(ValueError, match="needs a model"):
        AISettings.model_validate(data)
    data["providers"]["openai"]["model"] = "some-model"
    provider = build_provider(AISettings.model_validate(data), "key")
    assert isinstance(provider, OpenAIProvider) and provider.model == "some-model"


def test_cost():
    current = load_ai_settings().providers["anthropic"]
    assert current.cost(1_000_000, 100_000) == current.input_usd + current.output_usd / 10
    assert current.model_copy(update={"input_usd": None}).cost(1, 1) is None


# The text of a plan


def test_outline_is_read_back_in_every_language():
    outline = parse_outline("I bob. Nazariya\n1.1. A\n1.2 B\nII BOB Amaliyot\n2.1 C\n2.2 D")
    for word in ("bob", "боб", "глава", "chapter"):
        assert parse_outline(outline_text(outline, word)) == outline


def test_numbers_are_counted_again_and_other_sections_are_skipped():
    outline = parse_outline(
        "Kirish\nI bob. Bir\n1.1. A\n1.3. B\n\nIV bob. Ikki\n4.1. C\n4.2. D\nXulosa"
    )
    assert outline_text(outline, "bob") == (
        "I bob. Bir\n1.1. A\n1.2. B\n\nII bob. Ikki\n2.1. C\n2.2. D"
    )


@pytest.mark.parametrize(
    ("lines", "code"),
    [
        ("Salom, rejam yaxshimi", "shape"),
        ("1.1. Bobsiz paragraf", "shape"),
        ("I bob. A\n1.1. B\n1.2. C", "chapters"),
        ("I bob. A\n1.1. B\nII bob. C\n2.1. D\n2.2. E", "paragraphs"),
        ("I bob.\n1.1. B\n1.2. C", "title"),
        ("I bob. " + "a" * 251, "title"),
    ],
)
def test_bad_outline_is_explained(lines, code):
    with pytest.raises(OutlineError) as error:
        parse_outline(lines)
    assert error.value.code == code


def test_tasks():
    assert split_tasks(TASKS) == [
        "Nazariyani o'rganish",
        "Holatni tahlil qilish",
        "Taklif ishlab chiqish",
    ]
    for tasks, code in (("Bitta", "tasks"), ("a\n" * 9, "tasks"), ("a\n" + "b" * 401, "length")):
        with pytest.raises(PlanRefused) as refused:
            split_tasks(tasks)
        assert refused.value.code == code


# Sources


async def test_only_records_of_the_catalogues_with_a_registered_doi_are_found():
    catalogues = Catalogues()
    catalogues.registered.remove("10.1/digital")
    found = await catalogues.finder().find(["digital tourism services", "tourism services"])
    assert [(s.title, s.doi, s.origin) for s in found] == [
        ("Tourism without a DOI", None, "openalex"),
        ("Tourism services in regions", "10.2/regions", "crossref"),
    ]
    assert found[0].url.startswith("https://openalex.org/W")
    assert found[1].url == "https://doi.org/10.2/regions"
    assert found[1].authors == "Author B." and found[1].year == 2021


async def test_nothing_found_differs_from_unavailable():
    catalogues = Catalogues()
    catalogues.openalex = catalogues.crossref = []
    assert await catalogues.finder().find(["digital tourism"]) == []
    catalogues.broken = {"api.openalex.org"}
    assert await catalogues.finder().find(["digital tourism"]) == []
    catalogues.broken.add("api.crossref.org")
    with pytest.raises(SourceUnavailable):
        await catalogues.finder().find(["digital tourism"])


async def test_unchecked_doi_is_not_shown():
    catalogues = Catalogues()
    catalogues.broken = {"doi.org"}
    found = await catalogues.finder().find(["tourism services"])
    assert [s.title for s in found] == ["Tourism without a DOI"]


async def test_weak_matches_of_crossref_are_dropped():
    catalogues = Catalogues()
    catalogues.openalex = []
    assert await catalogues.finder().find(["soil salinity irrigation"]) == []


async def test_sources_in_russian_and_uzbek_have_a_place():
    catalogues = Catalogues()
    lists = {
        "digital": [record(f"Digital {n}", None) for n in range(5)],
        "цифровой": [record(f"Цифровой {n}", None) for n in range(5)],
        "o'zbekiston": [record(f"O‘zbekiston {n}", None) for n in range(5)],
    }

    async def openalex(query):
        return [
            Found(r["title"], "", 2021, None, None, r["title"], "openalex")
            for r in lists.get(query.split()[0], [])
        ]

    finder = catalogues.finder()
    finder._search_openalex = openalex
    queries = ["digital tourism", "tourism services", "цифровой туризм", "oʻzbekiston turizm"]
    titles = [s.title for s in await finder.find(queries)]
    assert titles == ["Цифровой 0", "O‘zbekiston 0", "Digital 0", "Digital 1"]
    # What English lacks is taken from the others.
    lists["digital"], catalogues.crossref = [], []
    titles = [s.title for s in await finder.find(queries)]
    assert titles == ["Цифровой 0", "O‘zbekiston 0", "Цифровой 1", "Цифровой 2"]
    # A plan made before has only the English queries.
    assert await finder.find(["digital tourism"]) == []


async def test_search_words_cannot_change_the_filter():
    catalogues = Catalogues()
    await catalogues.finder(openalex_key="k").find(["tourism, is_retracted:true | a"])
    first = catalogues.requests[0].url.params
    assert first["filter"].startswith("title_and_abstract.search:tourism is_retracted true a,is_")
    assert first["api_key"] == "k"


LIVE_QUERIES = [
    ["digital tourism Uzbekistan", "regional tourism digital services"],
    ["small business support Uzbekistan", "small business development policy"],
    ["soil salinity Aral Sea region", "soil salinity irrigation management"],
    ["bank credit risk Uzbekistan", "commercial bank credit risk"],
    ["primary school reading literacy Uzbekistan", "reading literacy primary education"],
]


@pytest.mark.skipif(os.environ.get("TEST_LIVE") != "1", reason="TEST_LIVE=1 is not set")
async def test_live_sources_exist():
    """Every source is asked for again by its own address in the catalogue it came from."""
    finder, shown = SourceFinder(), 0
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
        for queries in LIVE_QUERIES:
            for source in await finder.find(queries):
                shown += 1
                await asyncio.sleep(0.3)
                if source.origin == "openalex":
                    key = f"doi:{source.doi}" if source.doi else source.url.rsplit("/", 1)[-1]
                    response = await client.get(f"https://api.openalex.org/works/{key}")
                    title = response.json()["display_name"]
                else:
                    response = await client.get(f"https://api.crossref.org/works/{source.doi}")
                    title = response.json()["message"]["title"][0]
                assert response.status_code == 200
                assert title.split()[0].casefold() in source.title.casefold()
    await finder.close()
    assert shown >= len(LIVE_QUERIES)


# The whole way


async def prepared(w, provider=None, catalogues=None, **options):
    service = plan_service(w.sessions, provider, catalogues, **options)
    user = await w.users.get(123456789, "uz")
    return service, user.id


async def to_variants(service, user_id, lang="uz-latn"):
    plan = (await service.create(user_id, TOPIC, "Iqtisodiyot", lang)).plan
    while plan.next_question is not None:
        index = plan.next_question
        plan = await service.answer(plan.id, user_id, index, "" if index == 1 else f"Javob {index}")
    return (await service.propose(plan.id, user_id, plan.version)).plan


async def to_ready(service, user_id, lang="uz-latn"):
    plan = await to_variants(service, user_id, lang)
    plan = await service.choose(plan.id, user_id, 0, plan.version)
    await service.accept(plan.id, user_id, plan.version)
    await service.set_goal(plan.id, user_id, GOAL)
    await service.set_tasks(plan.id, user_id, TASKS)
    await service.review(plan.id, user_id)
    return await service.finish(plan.id, user_id)


async def test_whole_way(database):
    async with world(database) as w:
        provider, catalogues = FakeProvider(), Catalogues()
        service, user_id = await prepared(w, provider, catalogues)
        outcome = await to_ready(service, user_id)
        plan = outcome.plan
        assert plan.step == "ready" and outcome.unavailable == 0
        assert [g.number for g in plan.guide] == NUMBERS
        known = {r["title"] for r in catalogues.openalex + catalogues.crossref}
        assert set(plan.sources) == set(NUMBERS)
        assert {s.title for found in plan.sources.values() for s in found} == known
        assert await service.view(plan.id, user_id) == plan

        # Skipped questions are left out, and nothing about the person is sent.
        sent = json.loads(provider.calls[1][1])
        assert [a["answer"] for a in sent["answers"]] == [
            "Javob 0",
            "Javob 2",
            "Javob 3",
            "Javob 4",
        ]
        everything = "".join(system + data for system, data, _ in provider.calls)
        assert "123456789" not in everything
        for _, data, _ in provider.calls:
            assert set(json.loads(data)) <= {
                "topic",
                "direction",
                "answers",
                "plan",
                "goal",
                "tasks",
            }

        async with w.sessions() as session:
            rows = (
                await session.execute(text("SELECT step, status, cost_usd FROM ai_calls"))
            ).all()
        assert [row.step for row in rows] == ["questions", "variants", "review", "guide"]
        assert {row.status for row in rows} == {"done"}
        assert {row.cost_usd for row in rows} == {Decimal("0.014")}


async def test_personal_data_in_the_answers_is_removed(database):
    async with world(database) as w:
        provider = FakeProvider()
        service, user_id = await prepared(w, provider)
        typed = "Turizm 2015-2023 yillarda, +998 90 123 45 67, ali@mail.uz, @ali_uz, t.me/ali_uz"
        await service.create(user_id, typed, "Iqtisodiyot", "uz-latn")
        topic = json.loads(provider.calls[0][1])["topic"]
        assert topic.startswith("Turizm 2015-2023 yillarda, [...]")
        assert not any(part in topic for part in ("998", "45 67", "ali"))


async def test_daily_limit_and_failed_requests(database):
    async with world(database) as w:
        provider = FakeProvider()
        service, user_id = await prepared(w, provider, daily_requests=2)

        async def create():
            return await service.create(user_id, TOPIC, "Iqtisodiyot", "ru")

        async def refusal():
            with pytest.raises(AssistantRefused) as refused:
                await create()
            return refused.value.code

        # A failure is not the fault of the student, so it does not count.
        provider.queue = [down(), down()]
        assert [await refusal(), await refusal()] == ["failed", "failed"]
        await create()
        # A bad first answer is asked for once more, and both requests count.
        provider.queue = ["not json"]
        assert await refusal() == "limit"
        assert await refusal() == "limit"
        # Another student has an own limit.
        other = await w.users.get(2, "uz")
        await service.create(other.id, TOPIC, "Iqtisodiyot", "ru")
        async with w.sessions() as session:
            rows = await session.scalars(text("SELECT status FROM ai_calls ORDER BY id"))
            assert list(rows) == ["failed", "failed", "done", "blocked", "done"]
        assert len(await service.plans(user_id)) == 1


async def test_busy_service_is_asked_again(database):
    async with world(database) as w:
        provider = FakeProvider()
        service, user_id = await prepared(w, provider, daily_requests=1, pauses=(0, 0))
        provider.queue = [AIError("status_503"), AIError("status_429")]
        outcome = await service.create(user_id, TOPIC, "Iqtisodiyot", "ru")
        # Requests without an answer do not use up the limit of the student.
        assert len(outcome.plan.questions) == 5 and len(provider.calls) == 3

        other = (await w.users.get(2, "uz")).id
        for errors, asked in (([down()] * 3, 3), ([AIError("status_401")], 1)):
            provider.calls.clear()
            provider.queue = list(errors)
            with pytest.raises(AssistantRefused) as refused:
                await service.create(other, TOPIC, "Iqtisodiyot", "ru")
            assert refused.value.code == "failed" and len(provider.calls) == asked


async def test_answer_can_be_corrected_until_a_variant_is_chosen(database):
    async with world(database) as w:
        provider = FakeProvider()
        service, user_id = await prepared(w, provider)
        old = await to_variants(service, user_id)
        changed = await service.change_answer(old.id, user_id, 0, " Buxoro  viloyati ")
        assert (changed.step, changed.variants) == ("answers", None)
        assert changed.answers["0"] == "Buxoro viloyati" and changed.next_question is None
        # The old variants and their buttons are gone.
        for call in (
            service.choose(old.id, user_id, 0, old.version),
            service.propose(old.id, user_id, old.version),
            service.change_answer(old.id, user_id, 9, "Javob"),
            service.change_answer(old.id, user_id, 0, "a" * 601),
            service.change_answer(old.id, (await w.users.get(2, "uz")).id, 0, "Javob"),
        ):
            with pytest.raises(PlanRefused):
                await call
        # An answer that was taken back is not sent.
        await service.change_answer(old.id, user_id, 2, "")
        new = (await service.propose(old.id, user_id, changed.version)).plan
        sent = [a["answer"] for a in json.loads(provider.calls[-1][1])["answers"]]
        assert "Buxoro viloyati" in sent and "Javob 2" not in sent
        await service.choose(old.id, user_id, 0, new.version)
        with pytest.raises(PlanRefused):
            await service.change_answer(old.id, user_id, 0, "Javob")


async def test_second_attempt_saves_a_bad_answer(database):
    async with world(database) as w:
        provider = FakeProvider()
        service, user_id = await prepared(w, provider)
        provider.queue = [questions(questions=["Bitta?"])]
        outcome = await service.create(user_id, TOPIC, "Iqtisodiyot", "uz-latn")
        assert len(outcome.plan.questions) == 5 and len(provider.calls) == 2


async def test_slow_ai_is_given_up(database, monkeypatch):
    monkeypatch.setattr(assistant_module, "TOTAL_SECONDS", 0.2)

    class Slow(FakeProvider):
        async def complete(self, *args):
            await asyncio.sleep(30)

    async with world(database) as w:
        service, user_id = await prepared(w, Slow())
        with pytest.raises(AssistantRefused) as refused:
            await service.create(user_id, TOPIC, "Iqtisodiyot", "uz-latn")
        assert refused.value.code == "failed"
        async with w.sessions() as session:
            assert await session.scalar(text("SELECT status FROM ai_calls")) == "failed"


async def test_changing_the_plan_forgets_what_was_made_for_it(database):
    async with world(database) as w:
        service, user_id = await prepared(w)
        plan = (await to_ready(service, user_id)).plan
        edited = outline_text(plan.outline[:2], "bob").replace(
            "Xorijiy tajriba", "Mahalliy tajriba"
        )
        changed = await service.edit(plan.id, user_id, edited)
        assert (changed.step, changed.version) == ("outline", plan.version + 1)
        assert changed.outline[0].paragraphs[1] == "Mahalliy tajriba"
        assert (changed.goal, changed.tasks, changed.guide, changed.sources) == (None, [], [], {})
        async with w.sessions() as session:
            assert await session.scalar(text("SELECT count(*) FROM sources")) == 0
            assert await session.scalar(text("SELECT goal IS NULL AND guide IS NULL FROM plans"))
        # The old button "the plan suits me" was about another plan.
        with pytest.raises(PlanRefused):
            await service.accept(plan.id, user_id, plan.version)


async def test_old_variants_cannot_be_chosen(database):
    async with world(database) as w:
        service, user_id = await prepared(w)
        old = await to_variants(service, user_id)
        new = (await service.propose(old.id, user_id, old.version)).plan
        for call in (
            service.choose(old.id, user_id, 0, old.version),
            service.propose(old.id, user_id, old.version),
            service.choose(old.id, user_id, 3, new.version),
            service.finish(old.id, user_id),
            service.review(old.id, user_id),
            service.set_goal(old.id, user_id, GOAL),
        ):
            with pytest.raises(PlanRefused):
                await call
        assert (await service.choose(old.id, user_id, 2, new.version)).step == "outline"


async def test_plan_of_another_student_is_closed(database):
    async with world(database) as w:
        service, user_id = await prepared(w)
        plan = (await to_ready(service, user_id)).plan
        stranger = (await w.users.get(2, "uz")).id
        assert await service.view(plan.id, stranger) is None
        assert await service.delete(plan.id, stranger) is False
        for call in (
            service.edit(plan.id, stranger, outline_text(plan.outline, "bob")),
            service.accept(plan.id, stranger, plan.version),
            service.search_again(plan.id, stranger),
        ):
            with pytest.raises(PlanRefused):
                await call
        assert await service.delete(plan.id, user_id)
        assert await service.plans(user_id) == []


async def test_catalogues_that_are_down_can_be_asked_again(database):
    async with world(database) as w:
        catalogues = Catalogues()
        catalogues.broken = {"api.openalex.org", "api.crossref.org"}
        service, user_id = await prepared(w, catalogues=catalogues)
        outcome = await to_ready(service, user_id)
        assert outcome.unavailable == 6 and outcome.plan.sources == {}
        catalogues.broken = set()
        # Found nothing is an answer too.
        catalogues.openalex = catalogues.crossref = []
        outcome = await service.search_again(outcome.plan.id, user_id)
        assert outcome.unavailable == 0
        assert outcome.plan.sources == {number: [] for number in NUMBERS}


async def test_slow_search_does_not_lose_the_plan(database, monkeypatch):
    monkeypatch.setattr(service_module, "SEARCH_SECONDS", 0.2)
    async with world(database) as w:
        service, user_id = await prepared(w)

        async def slow(queries):
            if queries[0].endswith("1"):
                await asyncio.sleep(30)
            return []

        monkeypatch.setattr(service._finder, "find", slow)
        outcome = await to_ready(service, user_id)
        assert outcome.unavailable == 2 and set(outcome.plan.sources) == set(NUMBERS[2:])


# The file


async def finished_plan(w, lang="uz-latn"):
    service, user_id = await prepared(w)
    return (await to_ready(service, user_id, lang)).plan


async def test_file_follows_the_template(database):
    template = config()
    async with world(database) as w:
        plan = await finished_plan(w)
    data = plan_file(plan, template)
    document = Document(io.BytesIO(data))
    section = document.sections[0]
    margins = template.page.margins
    assert round(section.left_margin / Mm(1)) == margins.left_mm
    assert round(section.right_margin / Mm(1)) == margins.right_mm
    normal = document.styles["Normal"]
    assert normal.font.name == template.body.font
    assert normal.font.size == Pt(template.body.size_pt)
    keys = {issue.message_key for issue in check_document(data, template).issues}
    # The plan has no introduction of its own, where the numbers of pages would start.
    # Its list of chapters looks like headings to the checker.
    keys -= {"page.number_too_early", "heading.unsure"}
    assert not {key for key in keys if key.startswith(("page.", "body.", "heading."))}

    lines = [p.text for p in document.paragraphs]
    assert "KIRISH" in lines and "FOYDALANILGAN ADABIYOTLAR RO‘YXATI" in lines
    assert "I bob. Raqamli turizmning nazariy asoslari" in lines
    assert "1. Nazariyani o'rganish" in lines and f"Maqsad: {GOAL}" in lines
    assert any("https://doi.org/10.1/digital" in line for line in lines)
    headings = [p.text for p in document.paragraphs if p.style.name == "Heading 2"]
    assert len(headings) == 6


@pytest.mark.parametrize(
    ("lang", "chapter", "none"),
    [
        ("uz-latn", "I bob. ", "topilmadi"),
        ("uz-cyrl", "I боб. ", "топилмади"),
        ("ru", "Глава I. ", "не найдены"),
        ("en", "Chapter I. ", "not found"),
    ],
)
async def test_file_without_a_template_in_every_language(database, lang, chapter, none):
    async with world(database) as w:
        catalogues = Catalogues()
        catalogues.openalex = catalogues.crossref = []
        service, user_id = await prepared(w, catalogues=catalogues)
        plan = (await to_ready(service, user_id, lang)).plan
    document = Document(io.BytesIO(plan_file(plan, TemplateConfig())))
    lines = [p.text for p in document.paragraphs]
    assert any(line.startswith(chapter) for line in lines)
    assert sum(line == f"– {none}" for line in lines) == 6
