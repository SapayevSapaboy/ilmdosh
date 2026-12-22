"""Links between the text and the list of references: "[2; 15-b.]" or footnotes."""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from docengine.document import Paragraph
from docengine.issues import Finding, Severity
from docengine.rules.base import TEXT_ZONES, Context, differs, show
from docengine.rules.layout import MISMATCH_SHARE, required_font
from docengine.structure import Role, normalize
from docengine.template import SectionKey

_BRACKETS = re.compile(r"\[(\d[^\[\]]{0,60})\]")
_CITED = re.compile(r"^(\d{1,3}(?:\.\d{1,3})?)(?:\s*[-–—]\s*(\d{1,3}))?$")
_ENTRY_NUMBER = re.compile(r"^\s*\[?(\d{1,3}(?:\.\d{1,3})?)[\].)]*\s+")
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")
_URL = re.compile(r"(?:https?://|www\.)[^\s,;)>\]]+", re.IGNORECASE)
_PAGES = re.compile(r"\d\s*[-–]?\s*(?:b|bet|б|бет|с|p|pp)\b|\b(?:b|с|p|pp)\.\s*\d", re.IGNORECASE)
_REPEATED = re.compile(
    r"o'sha (?:manba|joy|asar|yerda)|shu (?:manba|asar)|ko'rsatilgan (?:asar|manba)"
    r"|ўша (?:манба|жой|асар|ерда)|там же|указ\.? ?соч|ibid|op\. ?cit"
)
_WORD = re.compile(r"[^\W\d_]{4,}")
SAME_SOURCE_OVERLAP = 0.6


@dataclass(frozen=True)
class Entry:
    index: int
    number: str
    text: str


def cited_numbers(text: str) -> list[str]:
    """Reference numbers cited as "[1]", "[2; 15-b.]" or "[3-5]"."""
    numbers: list[str] = []
    for content in _BRACKETS.findall(text):
        found: list[str] = []
        for part in re.split(r"[;,]", content):
            match = _CITED.match(part.split(":")[0].strip())
            if not match:
                continue  # Pages, such as "15-b." or "с. 20".
            first, last = match.groups()
            if last and first.isdigit() and int(first) < int(last) <= int(first) + 50:
                found += map(str, range(int(first), int(last) + 1))
            else:
                found.append(first)
        # "[0; 1]" is a mathematical interval.
        if "0" not in found:
            numbers += found
    return numbers


def same_source(note: str, entry: str) -> bool:
    """Whether a footnote cites the entry of the list. Footnotes are often shortened."""
    urls = {_clean_url(url) for url in _URL.findall(note)}
    if urls & {_clean_url(url) for url in _URL.findall(entry)}:
        return True
    note_words, entry_words = _words(note), _words(entry)
    common = note_words & entry_words
    shortest = min(len(note_words), len(entry_words))
    if shortest >= 3 and len(common) / shortest >= SAME_SOURCE_OVERLAP:
        return True
    author = _WORD.search(normalize(entry))
    years = set(_YEAR.findall(note)) & set(_YEAR.findall(entry))
    return bool(author and years and author.group()[:5] in note_words)


class ReferenceRule:
    def check(self, context: Context) -> Iterator[Finding]:
        expected = context.config.references
        entries = self._entries(context)
        start = context.structure.section(SectionKey.REFERENCES)
        list_index = start.index if start else None
        if start and expected.min_count and len(entries) < expected.min_count:
            params = {"expected": expected.min_count, "actual": len(entries)}
            yield Finding("reference", "reference.too_few", block=list_index, params=params)
        for paragraph in context.paragraphs([SectionKey.REFERENCES], Role.TEXT, Role.SUBHEADING):
            yield from required_font(
                context, paragraph.index, "reference", expected.font, expected.size_pt
            )
        if expected.order == "alphabetical":
            yield from self._alphabetical(entries)
        if expected.citation == "brackets":
            yield from self._brackets(context, entries, expected.order == "citation")
        elif expected.citation == "footnote":
            yield from self._footnotes(context, entries)

    @staticmethod
    def _entries(context: Context) -> list[Entry]:
        entries: list[Entry] = []
        paragraphs = [
            p for p in context.paragraphs([SectionKey.REFERENCES], Role.TEXT) if len(p.text) >= 12
        ]
        numbered = sum(bool(_ENTRY_NUMBER.match(p.full_text)) for p in paragraphs)
        for paragraph in paragraphs:
            match = _ENTRY_NUMBER.match(paragraph.full_text)
            if match:
                text = paragraph.full_text[match.end() :]
                entries.append(Entry(paragraph.index, match.group(1), text))
            elif entries and numbered > len(paragraphs) / 2:
                last = entries[-1]  # A continuation typed on a new line.
                entries[-1] = Entry(last.index, last.number, f"{last.text} {paragraph.text}")
            else:
                number = str(len(entries) + 1)
                entries.append(Entry(paragraph.index, number, paragraph.text))
        return entries

    @staticmethod
    def _alphabetical(entries: list[Entry]) -> Iterator[Finding]:
        previous: dict[bool, str] = {}
        for entry in entries:
            name = "".join(c for c in normalize(entry.text) if c.isalpha())[:20]
            if not name:
                continue
            latin = name[0].isascii()
            if name < previous.get(latin, ""):
                yield Finding("reference", "reference.order", Severity.UNCERTAIN, entry.index)
            previous[latin] = name

    @staticmethod
    def _brackets(context: Context, entries: list[Entry], by_citation: bool) -> Iterator[Finding]:
        known = {entry.number for entry in entries}
        used: list[str] = []
        for paragraph in context.paragraphs(TEXT_ZONES, Role.TEXT, Role.CAPTION, Role.NOTE):
            for number in cited_numbers(paragraph.text):
                if number not in used:
                    used.append(number)
                if entries and number not in known:
                    params = {"number": number}
                    yield Finding(
                        "reference", "reference.not_in_list", block=paragraph.index, params=params
                    )
        if not used:
            if context.structure.main_chapters:
                params = {"expected": "brackets"}
                yield Finding("reference", "reference.no_citations", params=params)
            return
        for entry in entries:
            if entry.number not in used:
                yield Finding("reference", "reference.unused", block=entry.index)
        listed = [n for n in used if n in known and n.isdigit()]
        if by_citation and listed != sorted(listed, key=int):
            yield Finding("reference", "reference.citation_order", Severity.WARNING)

    def _footnotes(self, context: Context, entries: list[Entry]) -> Iterator[Finding]:
        used: set[str] = set()
        notes: list[tuple[Paragraph, Paragraph]] = []
        for paragraph in context.document.blocks:
            if not isinstance(paragraph, Paragraph):
                continue
            if context.structure.zones[paragraph.index] in TEXT_ZONES:
                for note_id in paragraph.footnotes:
                    if note := context.document.footnotes.get(note_id):
                        notes.append((paragraph, note))
                if cited_numbers(paragraph.text):
                    params = {"expected": "footnote"}
                    yield Finding(
                        "reference", "reference.wrong_style", block=paragraph.index, params=params
                    )
        if not notes:
            if context.structure.main_chapters:
                params = {"expected": "footnote"}
                yield Finding("reference", "reference.no_citations", params=params)
            return

        for paragraph, note in notes:
            yield from self._note_format(context, paragraph, note)
            matches = {entry.number for entry in entries if same_source(note.text, entry.text)}
            used |= matches
            if not matches and entries and _is_citation(note.text):
                # Footnotes are written freely, so a mismatch is only a hint.
                yield Finding(
                    "reference", "reference.note_not_in_list", Severity.UNCERTAIN, paragraph.index
                )
        for entry in entries:
            if entry.number not in used:
                yield Finding("reference", "reference.unused", Severity.UNCERTAIN, entry.index)

    @staticmethod
    def _note_format(context: Context, paragraph: Paragraph, note: Paragraph) -> Iterator[Finding]:
        expected = context.config.references
        font, size = expected.footnote_font, expected.footnote_size_pt
        runs = [run for run in note.runs if run.text.strip() and not run.format.raised]
        if not runs:
            return
        longest = max(runs, key=lambda run: len(run.text))
        if font and note.share(lambda r: r.font.casefold() != font.casefold()) > MISMATCH_SHARE:
            wrong = next(r for r in runs if r.font.casefold() != font.casefold())
            params = {"expected": font, "actual": wrong.font}
            yield Finding(
                "reference",
                "reference.note_font",
                block=paragraph.index,
                params=params,
                auto_fixable=True,
            )
        if differs(longest.format.size_pt, size, 0.25):
            params = {"expected": show(size or 0), "actual": show(longest.format.size_pt)}
            yield Finding(
                "reference",
                "reference.note_size",
                block=paragraph.index,
                params=params,
                auto_fixable=True,
            )


def _is_citation(note: str) -> bool:
    """An explanation in a footnote, unlike a source, has no year, link or pages."""
    text = normalize(note)
    if len(_words(note)) < 2 and not _URL.search(note):
        return False
    if _REPEATED.search(text):
        return False
    return bool(_YEAR.search(text) or _URL.search(text) or _PAGES.search(text))


def _words(text: str) -> set[str]:
    """Word beginnings, so that different endings still match."""
    return {word[:5] for word in _WORD.findall(_URL.sub(" ", normalize(text)))}


def _clean_url(url: str) -> str:
    url = re.sub(r"^(?:https?://)?(?:www\.)?", "", url.lower())
    return url.rstrip("/.")
