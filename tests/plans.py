"""A replaced AI and replaced catalogues for tests of the plan assistant."""

import json
from urllib.parse import unquote

import httpx

from app.ai_settings import load_ai_settings
from app.services.ai import AIError, Completion
from app.services.plans.assistant import DatabaseCallLog, PlanAssistant
from app.services.plans.service import PlanService
from app.services.plans.sources import SourceFinder

TOPIC = "Hududiy turizmni rivojlantirishda raqamli xizmatlardan foydalanish"
QUESTIONS = [
    "Tadqiqot qaysi hudud misolida olib boriladi?",
    "Qaysi davr ma'lumotlari tahlil qilinadi?",
    "Qanday statistik manbalardan foydalana olasiz?",
    "Asosiy muammo nimada deb o'ylaysiz?",
    "Ish natijasidan kim foydalanadi?",
]
PLANS = [
    {
        "difference": "Xizmat sifatini oshirishga urg'u beradi",
        "chapters": [
            {
                "title": "Raqamli turizmning nazariy asoslari",
                "paragraphs": ["Raqamli xizmat tushunchasi", "Xorijiy tajriba"],
            },
            {
                "title": "Buxoro viloyatida turizm holati",
                "paragraphs": ["Turistik oqim tahlili", "Raqamli xizmatlar darajasi"],
            },
            {
                "title": "Raqamli xizmatlarni rivojlantirish yo'llari",
                "paragraphs": ["Yagona platforma taklifi", "Samaradorlikni baholash"],
            },
        ],
    }
]
NUMBERS = ["1.1", "1.2", "2.1", "2.2", "3.1", "3.2"]


def questions(**changes) -> dict:
    return {"writing_request": False, "questions": QUESTIONS} | changes


def variants(**changes) -> dict:
    return {"writing_request": False, "variants": PLANS * 3} | changes


def review(count: int = 2, **changes) -> dict:
    return {
        "writing_request": False,
        "goal_fits": True,
        "goal_comment": "Maqsad mavzuga mos.",
        "tasks": [
            {"number": n, "paragraphs": ["1.1"], "fits": True, "comment": "Paragrafga mos."}
            for n in range(1, count + 1)
        ],
    } | changes


def guide(numbers=NUMBERS, **changes) -> dict:
    return {
        "writing_request": False,
        "paragraphs": [
            {
                "number": number,
                "questions": ["Qanday turlari bor?", "Ular nimasi bilan farq qiladi?"],
                "evidence": ["Statistika qo'mitasi ma'lumotlari"],
                "search_queries": [
                    f"digital tourism {number[0]}",
                    "tourism services",
                    "цифровой туризм",
                    "raqamli turizm",
                ],
            }
            for number in numbers
        ],
    } | changes


class FakeProvider:
    """Answers by the fields of the schema: with good values unless told otherwise."""

    name, model = "fake", "fake-model"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.answers = {
            "questions": questions(),
            "variants": variants(),
            "tasks": None,
            "paragraphs": None,
        }
        # Returned or raised first, one per request.
        self.queue: list = []

    async def complete(self, system: str, data: str, schema: dict) -> Completion:
        self.calls.append((system, data, schema))
        if self.queue:
            answer = self.queue.pop(0)
            if isinstance(answer, Exception):
                raise answer
        else:
            answer = self._usual(json.loads(data), schema)
        text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
        return Completion(text, 1000, 500)

    def _usual(self, data: dict, schema: dict) -> dict:
        kind = next(name for name in self.answers if name in schema["properties"])
        if self.answers[kind]:
            return self.answers[kind]
        if kind == "tasks":
            return review(len(data["tasks"]))
        return guide([p["number"] for chapter in data["plan"] for p in chapter["paragraphs"]])

    async def close(self) -> None:
        pass


def down() -> AIError:
    return AIError("connection")


class Catalogues:
    """OpenAlex, Crossref and the DOI registry with a few records."""

    def __init__(self) -> None:
        self.openalex = [
            record("Digital tourism services", "10.1/digital"),
            record("Tourism without a DOI", None),
        ]
        self.crossref = [record("Tourism services in regions", "10.2/regions")]
        self.registered = {"10.1/digital", "10.2/regions"}
        self.broken: set[str] = set()
        self.requests: list[httpx.Request] = []

    def finder(self, **options) -> SourceFinder:
        return SourceFinder(transport=httpx.MockTransport(self._answer), pause=0, **options)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.url.host
        if host in self.broken:
            return httpx.Response(503)
        if host == "doi.org":
            doi = unquote(request.url.path).removeprefix("/api/handles/")
            known = doi in self.registered
            return httpx.Response(200 if known else 404, json={"responseCode": 1 if known else 100})
        if host == "api.openalex.org":
            return httpx.Response(200, json={"results": [_openalex(r) for r in self.openalex]})
        items = [_crossref(r) for r in self.crossref]
        return httpx.Response(200, json={"message": {"items": items}})


def record(title: str, doi: str | None, year: int = 2021) -> dict:
    return {"title": title, "doi": doi, "year": year}


def _openalex(item: dict) -> dict:
    return {
        "id": "https://openalex.org/W" + str(abs(hash(item["title"])) % 10**6),
        "display_name": item["title"],
        "doi": f"https://doi.org/{item['doi']}" if item["doi"] else None,
        "publication_year": item["year"],
        "authorships": [{"author": {"display_name": "A. Author"}}],
        "primary_location": {"source": {"display_name": "Journal"}},
    }


def _crossref(item: dict) -> dict:
    return {
        "DOI": item["doi"],
        "title": [item["title"]],
        "type": "journal-article",
        "author": [{"family": "Author", "given": "B."}],
        "issued": {"date-parts": [[item["year"], 5]]},
        "container-title": ["Journal"],
    }


def plan_service(
    sessions, provider=None, catalogues=None, daily_requests: int = 20, pauses=()
) -> PlanService:
    # The prices of one provider, whichever is chosen in ai.yaml now.
    update = {"provider": "anthropic", "daily_requests": daily_requests}
    settings = load_ai_settings().model_copy(update=update)
    calls = DatabaseCallLog(sessions, settings)
    assistant = PlanAssistant(provider or FakeProvider(), calls, pauses)
    return PlanService(sessions, assistant, (catalogues or Catalogues()).finder())
