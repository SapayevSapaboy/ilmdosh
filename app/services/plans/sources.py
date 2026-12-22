"""Finds scientific sources. Only records of OpenAlex and Crossref are ever returned.

The AI gives nothing but keywords. A DOI is shown after the DOI registry has confirmed it.
"""

import asyncio
import html
import logging
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from app.logs import log_failure

logger = logging.getLogger(__name__)

OPENALEX = "https://api.openalex.org/works"
CROSSREF = "https://api.crossref.org/works"
REGISTRY = "https://doi.org/api/handles/"

PER_PARAGRAPH = 4
# The queries after these are in the languages of the country.
ENGLISH_QUERIES = 2
TIMEOUT_SECONDS = 15
# Crossref allows one search per second and one at a time.
CROSSREF_PAUSE = 1.1
TYPES = (
    "article|review|book|book-chapter|dissertation|conference-paper|preprint|report",
    (
        "journal-article",
        "book",
        "book-chapter",
        "monograph",
        "edited-book",
        "reference-book",
        "dissertation",
        "proceedings-article",
        "report",
        "posted-content",
    ),
)
AUTHORS_SHOWN = 3
_TAGS = re.compile(r"<[^>]+>")
_APOSTROPHES = re.compile("[’‘ʻʼ`´]")


@dataclass(frozen=True)
class Found:
    title: str
    authors: str
    year: int | None
    journal: str | None
    doi: str | None
    url: str
    # "openalex" or "crossref"
    origin: str


class SourceUnavailable(Exception):
    """Neither catalogue has answered, which is not the same as finding nothing."""


class SourceFinder:
    def __init__(
        self,
        openalex_key: str | None = None,
        mailto: str | None = None,
        transport=None,
        pause: float = CROSSREF_PAUSE,
    ) -> None:
        self._client = httpx.AsyncClient(
            timeout=TIMEOUT_SECONDS,
            transport=transport,
            follow_redirects=True,
            headers={"User-Agent": "thesis-plan-assistant/1.0"},
        )
        self._openalex_key = openalex_key
        self._mailto = mailto
        self._pause = pause
        self._crossref = asyncio.Lock()
        self._crossref_time = 0.0

    async def close(self) -> None:
        await self._client.aclose()

    async def find(self, queries: list[str]) -> list[Found]:
        """Up to four sources for a paragraph: one in Russian and one in Uzbek, if there are any,
        then the English ones, from the narrow query to the broad one.

        Raises SourceUnavailable when no catalogue could be asked.
        """
        found: list[Found] = []
        spare: list[Found] = []
        answered = False
        english, local = queries[:ENGLISH_QUERIES], queries[ENGLISH_QUERIES:]
        # Crossref is slow and answers one request at a time, so it gets only the English ones.
        steps = [(self._search_openalex, query, 1) for query in local]
        for search in (self._search_openalex, self._search_crossref):
            steps += [(search, query, PER_PARAGRAPH) for query in english]
        for search, query, wanted in steps:
            try:
                records = await search(_keywords(query))
            except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
                # The address holds the keywords of the student, so only the place is logged.
                log_failure(logger, "Search of sources", exc)
                continue
            answered = True
            spare += await self._take(records, found, wanted)
            if len(found) == PER_PARAGRAPH:
                return found
        if not answered:
            raise SourceUnavailable
        # English has given too little: more of what the other languages have.
        await self._take(spare, found, PER_PARAGRAPH)
        return found

    async def _take(self, records: list[Found], found: list[Found], wanted: int) -> list[Found]:
        """Add up to the wanted number of new records to the found ones. Returns the rest."""
        for number, record in enumerate(records):
            if wanted == 0 or len(found) == PER_PARAGRAPH:
                return records[number:]
            if any(_same(record, other) for other in found):
                continue
            if record.doi is None or await self._doi_exists(record.doi):
                found.append(record)
                wanted -= 1
        return []

    async def _doi_exists(self, doi: str) -> bool:
        try:
            response = await self._client.get(REGISTRY + quote(doi, safe="/"))
            return response.status_code == 200 and response.json().get("responseCode") == 1
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            log_failure(logger, "Check of a DOI", exc)
            return False

    async def _search_openalex(self, query: str) -> list[Found]:
        params = {
            "filter": f"title_and_abstract.search:{query},is_retracted:false,type:{TYPES[0]}",
            "per-page": "10",
            "select": "id,display_name,doi,publication_year,authorships,primary_location",
        }
        if self._openalex_key:
            params["api_key"] = self._openalex_key
        response = await self._client.get(OPENALEX, params=params)
        response.raise_for_status()
        return [found for item in response.json()["results"] if (found := _openalex(item))]

    async def _search_crossref(self, query: str) -> list[Found]:
        params = {
            "query.bibliographic": query,
            "rows": "10",
            "select": "DOI,title,author,issued,container-title,type",
        }
        if self._mailto:
            params["mailto"] = self._mailto
        async with self._crossref:
            await asyncio.sleep(max(0.0, self._crossref_time + self._pause - time.monotonic()))
            try:
                response = await self._client.get(CROSSREF, params=params)
            finally:
                self._crossref_time = time.monotonic()
        response.raise_for_status()
        found = [_crossref(item) for item in response.json()["message"]["items"]]
        # Crossref returns everything with any of the words, so weak matches are dropped.
        return [record for record in found if record and _relevant(record.title, query)]


def _keywords(query: str) -> str:
    """Only words: commas, colons and bars would change the meaning of the filter."""
    # The letters o' and g' are typed with many signs, and the catalogue knows the plain one.
    return " ".join(re.findall(r"\w+(?:'\w+)*", _APOSTROPHES.sub("'", query)))


def _openalex(item: dict[str, Any]) -> Found | None:
    title = _text(item.get("display_name"))
    if not title:
        return None
    names = [(a.get("author") or {}).get("display_name") for a in item.get("authorships") or []]
    source = (item.get("primary_location") or {}).get("source") or {}
    doi = (item.get("doi") or "").removeprefix("https://doi.org/") or None
    return Found(
        title=title,
        authors=_authors(names),
        year=item.get("publication_year"),
        journal=_text(source.get("display_name")),
        doi=doi,
        url=f"https://doi.org/{doi}" if doi else item["id"],
        origin="openalex",
    )


def _crossref(item: dict[str, Any]) -> Found | None:
    title = _text(next(iter(item.get("title") or []), None))
    if not title or item.get("type") not in TYPES[1]:
        return None
    names = [
        " ".join(filter(None, (a.get("family"), a.get("given")))) or a.get("name")
        for a in item.get("author") or []
    ]
    date = (item.get("issued") or {}).get("date-parts") or [[None]]
    return Found(
        title=title,
        authors=_authors(names),
        year=date[0][0] if date[0] else None,
        journal=_text(next(iter(item.get("container-title") or []), None)),
        doi=item["DOI"],
        url=f"https://doi.org/{item['DOI']}",
        origin="crossref",
    )


def _text(value: str | None) -> str | None:
    return " ".join(_TAGS.sub("", html.unescape(value)).split()) if value else None


def _authors(names: list[str | None]) -> str:
    known = [name for name in names if name]
    more = " et al." if len(known) > AUTHORS_SHOWN else ""
    return ", ".join(known[:AUTHORS_SHOWN]) + more


def _stems(text: str) -> set[str]:
    return {word[:6] for word in re.findall(r"\w{4,}", text.casefold())}


def _relevant(title: str, query: str) -> bool:
    wanted = _stems(query)
    return len(wanted & _stems(title)) >= max(2, (len(wanted) + 1) // 2)


def _same(one: Found, other: Found) -> bool:
    return one.url == other.url or one.title.casefold() == other.title.casefold()
