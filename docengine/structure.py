"""Finds headings, sections, contents entries and captions.

Students rarely use Word heading styles, so after the styles the text itself is examined.
A guess with weak evidence is marked as not confident.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import StrEnum

from docengine.document import Block, Document, Paragraph, Table
from docengine.numbering import from_roman
from docengine.template import SectionKey, TemplateConfig

APOSTROPHE_SIGNS = "'‘’ʻʼ`´ʹ′"
APOSTROPHES = str.maketrans(dict.fromkeys(APOSTROPHE_SIGNS[1:], "'"))
# The letters of the new Latin alphabet, which some authors already use.
NEW_LETTERS = {"ş": "sh", "ç": "ch", "ö": "o'", "õ": "o'", "ō": "o'", "ğ": "g'", "ḡ": "g'"}
_NEW_LETTERS = str.maketrans(NEW_LETTERS | {"ı": "i", "\u0307": ""})
# Letters typed instead of Roman numerals: Cyrillic ones, and a small "l" that looks like "I".
ROMAN_LOOKALIKES = str.maketrans(
    {"І": "I", "Х": "X", "і": "i", "х": "x", "С": "C", "с": "c", "l": "I"}
    | {"П": "II", "п": "II", "Ш": "III", "ш": "III"}
)
SYMBOL_FONTS = {"symbol", "wingdings", "wingdings 2", "wingdings 3", "webdings", "cambria math"}
MONOSPACE = {"courier", "courier new", "consolas", "lucida console", "monaco", "menlo"}
SEPARATORS = r"[\s.:\-–—]*"

# "bob" may be typed with letters of both alphabets that look the same.
_CHAPTER_WORD = r"(?:[bбв][oо][bбв]|глава|chapter)(?![\w'-]\w)"
# Beginnings of ordinal numerals, so that "ikkinchi" and "вторая" are numbers too.
_ORDINALS = (
    ("birinchi", "биринчи", "перв", "first"),
    ("ikkinchi", "иккинчи", "втор", "second"),
    ("uchinchi", "учинчи", "трет", "third"),
    ("to'rtinchi", "тўртинчи", "четв[её]рт", "fourth"),
    ("beshinchi", "бешинчи", "пят", "fifth"),
    ("oltinchi", "олтинчи", "шест", "sixth"),
)
_ORDINAL = rf"(?:{'|'.join(word for words in _ORDINALS for word in words)})(?:ая)?(?!\w)"
_CHAPTER_NUMBER = rf"([IVXLCІХПШ]{{1,7}}|\d{{1,2}}|{_ORDINAL})"
_CHAPTER = re.compile(
    rf"^\s*(?:{_CHAPTER_NUMBER}\s*[.\-–—]?\s*{_CHAPTER_WORD}"
    rf"|{_CHAPTER_WORD}\s*{_CHAPTER_NUMBER}(?!\w)){SEPARATORS}",
    re.IGNORECASE,
)
_NUMBERED = re.compile(r"^\s*§?\s*(\d{1,2}(?:\.\d{1,2}){1,2})(?!\.?[\d%])\.?\s*")
_TABLE_WORDS = "jadval|жадвал|таблица|table"
_FIGURE_WORDS = "rasm|расм|рисунок|рис|figure|fig|diagramma|диаграмма|grafik|график|surat|chizma"
_CAPTION_NUMBER = r"\d{1,2}(?:\s*\.\s*\d{1,3})*"
_CAPTION = re.compile(
    rf"^\s*(?:({_CAPTION_NUMBER})\s*[.\-–—]*\s*({_TABLE_WORDS}|{_FIGURE_WORDS})"
    rf"|({_TABLE_WORDS}|{_FIGURE_WORDS})\.?\s*№?\s*({_CAPTION_NUMBER}))(?![\w'])",
    re.IGNORECASE,
)
_SUMMARY = re.compile(r"\b(xulosa|хулоса|вывод|conclusion)", re.IGNORECASE)
_CONTINUED = re.compile(r"^[\s.,:(\-–—]*\w{0,4}\s*(?:davomi|давоми|продолжение|continued)\b", re.I)
_NOTE = re.compile(r"^\W*(manba|izoh|манба|изоҳ|источник|примечание|source|note)\b", re.IGNORECASE)
# Other usual titles of the contents. The right one is in the template.
_CONTENTS_TITLES = {
    "mundarija",
    "reja",
    "мундарижа",
    "режа",
    "оглавление",
    "содержание",
    "contents",
    "table of contents",
}
_TOC_PAGE = re.compile(r"(?:\t|\s{2,}|[.…_·]{2,}|\s)[\s.…_·]*(\d{1,3})\s*$")


class Role(StrEnum):
    EMPTY = "empty"
    SECTION = "section"
    HEADING = "heading"
    SUBHEADING = "subheading"
    CONTENTS = "contents"
    CAPTION = "caption"
    TABLE = "table"
    FIGURE = "figure"
    FORMULA = "formula"
    CODE = "code"
    NOTE = "note"
    TEXT = "text"


@dataclass
class Heading:
    index: int
    level: int
    numbers: tuple[int, ...]
    prefix: str
    title: str
    confident: bool
    # "I bob bo'yicha xulosa": belongs to a chapter but does not start one.
    is_summary: bool = False
    # Paragraphs after the heading that hold the rest of its title.
    title_lines: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class SectionStart:
    index: int
    key: SectionKey
    exact: bool


@dataclass(frozen=True)
class Caption:
    index: int
    kind: str  # "table" or "figure"
    numbers: tuple[int, ...]
    prefix: str
    object_index: int | None
    # "1-jadval davomi": the rest of a table that did not fit on the page.
    continued: bool = False
    # Typed in a text box, whose formatting and number are not changed.
    in_box: bool = False

    @property
    def position(self) -> str | None:
        if self.object_index is None:
            return None
        return "above" if self.index < self.object_index else "below"


@dataclass
class ContentsEntry:
    index: int
    title: str
    page: int | None
    key: SectionKey | None = None
    level: int | None = None
    numbers: tuple[int, ...] = ()
    is_summary: bool = False

    @property
    def identity(self) -> tuple | None:
        if self.key:
            return (self.key,)
        if self.level:
            return (self.level, self.numbers, self.is_summary)
        return None


@dataclass
class Structure:
    roles: list[Role]
    zones: list[SectionKey | None]
    chapters: list[int | None]
    sections: list[SectionStart] = field(default_factory=list)
    headings: list[Heading] = field(default_factory=list)
    captions: list[Caption] = field(default_factory=list)
    contents: list[ContentsEntry] = field(default_factory=list)

    def section(self, key: SectionKey) -> SectionStart | None:
        return next((s for s in self.sections if s.key == key), None)

    @property
    def main_chapters(self) -> list[Heading]:
        """Without numbers a heading is a chapter only when no chapter has a number."""
        chapters = [h for h in self.headings if h.level == 1 and not h.is_summary]
        return [h for h in chapters if h.numbers] or chapters


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(APOSTROPHES)
    return " ".join(text.split()).casefold().translate(_NEW_LETTERS)


def close_letters(text: str) -> str:
    """ "K I R I S H" typed with a space after each letter becomes "KIRISH".

    Words of such a title are parted by two spaces or more.
    """
    words = re.split(r"\s{2,}", text.strip())
    spaced = [_spaced(word) for word in words]
    if sum(spaced) < 3:
        return text
    closed = (
        "".join(word.split()) if count else word for word, count in zip(words, spaced, strict=True)
    )
    return " ".join(closed)


def _spaced(word: str) -> int:
    """The number of letters typed apart, or 0 if the word is written as usual.

    An apostrophe, as in "O ' Z", and a final full stop may stand apart too.
    """
    parts = word.split()
    letters = sum(part[:1].isalpha() for part in parts)
    if letters < 2 or any(
        len(part) > 2 or part.strip(APOSTROPHE_SIGNS + ".:") and not _is_letter(part)
        for part in parts
    ):
        return 0
    return letters


def _is_letter(part: str) -> bool:
    """One letter, perhaps with the apostrophe of "O'" or "G'"."""
    return part[:1].isalpha() and (len(part) == 1 or part[1:] in APOSTROPHE_SIGNS)


def parse_heading(text: str) -> Heading | None:
    """Recognise "I bob ..." and "1.1 ..." by the text alone."""
    # One sign for a whole Roman numeral, such as "Ⅱ", becomes ordinary letters.
    text = re.sub(r"[Ⅰ-ⅿ]", lambda m: unicodedata.normalize("NFKC", m[0]), text)
    text = text.translate(APOSTROPHES)
    if match := _CHAPTER.match(text):
        number = _chapter_number(match.group(1) or match.group(2))
        if number is None:
            return None
        title = text[match.end() :].strip()
        summary = bool(_SUMMARY.search(title)) and len(title) < 60
        return Heading(-1, 1, (number,), match.group().strip(), title, True, summary)
    if match := _NUMBERED.match(text):
        numbers = tuple(int(part) for part in match.group(1).split("."))
        return Heading(
            -1, len(numbers), numbers, match.group().strip(), text[match.end() :].strip(), True
        )
    return None


def _chapter_number(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    for number, words in enumerate(_ORDINALS, 1):
        if any(re.match(word, text, re.IGNORECASE) for word in words):
            return number
    return from_roman(text.translate(ROMAN_LOOKALIKES))


def parse_caption(text: str) -> tuple[str, tuple[int, ...], str] | None:
    match = _CAPTION.match(text.translate(APOSTROPHES))
    if not match:
        return None
    number, word = match.group(1) or match.group(4), match.group(2) or match.group(3)
    kind = "table" if word.lower() in _TABLE_WORDS.split("|") else "figure"
    return kind, tuple(int(part) for part in number.split(".")), match.group().strip()


def find_caption_number(text: str) -> tuple[tuple[int, int], tuple[int, int], str] | None:
    """Positions of the whole caption prefix and of the number in it, and the word used."""
    match = _CAPTION.match(text.translate(APOSTROPHES))
    if not match:
        return None
    number, word = (1, 2) if match.group(1) else (4, 3)
    start = match.end() - len(match.group().lstrip())
    return (start, match.end()), match.span(number), match.group(word)


def analyze(document: Document, config: TemplateConfig) -> Structure:
    return _Analyzer(document, config).run()


class _Analyzer:
    def __init__(self, document: Document, config: TemplateConfig) -> None:
        self._blocks = document.blocks
        self._names = [
            (section.key, normalize(name))
            for section in config.sections or []
            for names in section.names.values()
            for name in names
        ]
        count = len(self._blocks)
        self._result = Structure([Role.TEXT] * count, [None] * count, [None] * count)

    def run(self) -> Structure:
        self._mark_simple_roles()
        self._find_contents()
        self._find_headings()
        self._find_sections()
        self._join_split_titles()
        self._assign_zones()
        self._find_captions()
        self._mark_text_roles()
        return self._result

    def _mark_simple_roles(self) -> None:
        for block in self._blocks:
            if isinstance(block, Table):
                role = Role.FIGURE if block.has_figure else Role.TABLE
            elif block.is_empty:
                role = Role.EMPTY
            elif block.has_figure:
                role = Role.FIGURE
            else:
                continue
            self._result.roles[block.index] = role

    # Contents

    def _find_contents(self) -> None:
        start = next(
            (
                block.index
                for block in self._blocks
                if isinstance(block, Paragraph)
                and not block.in_toc
                and self._match_section(block) == (SectionKey.CONTENTS, True)
            ),
            None,
        )
        exact = start is not None
        if not exact and any(key == SectionKey.CONTENTS for key, _ in self._names):
            start = self._contents_by_other_title()
        if start is not None:
            self._result.sections.append(SectionStart(start, SectionKey.CONTENTS, exact))
            self._result.roles[start] = Role.SECTION
            self._read_contents(start + 1)
        for block in self._blocks:
            if isinstance(block, Paragraph) and block.in_toc and not block.is_empty:
                if self._result.roles[block.index] != Role.CONTENTS:
                    self._result.roles[block.index] = Role.CONTENTS
                    self._result.contents.append(self._block_entry(block))

    def _contents_by_other_title(self) -> int | None:
        """A line such as "Reja" or "Оглавление" that has lines of contents after it."""
        for block in self._blocks:
            if not isinstance(block, Paragraph) or block.in_toc:
                continue
            if normalize(block.text).strip(" .:") not in _CONTENTS_TITLES:
                continue
            following = [b for b in self._blocks[block.index + 1 :][:12] if not _is_blank(b)][:4]
            lines = [
                isinstance(b, Paragraph) and (b.in_toc or self._block_entry(b).identity is not None)
                for b in following
            ]
            if sum(lines) >= 2 or following and isinstance(following[0], Table):
                return block.index
        return None

    def _read_contents(self, start: int) -> None:
        """Read typed contents until the text itself begins."""
        seen: set[tuple] = set()
        for block in self._blocks[start:]:
            if isinstance(block, Table):
                if seen or len(block.rows) < 3:
                    return
                for row in block.rows:
                    text = "  ".join(cell.strip() for cell in row if cell.strip())
                    if text:
                        self._add_entry(self._contents_entry(block.index, text), seen)
                self._result.roles[block.index] = Role.CONTENTS
                continue
            if block.is_empty:
                continue
            entry = self._block_entry(block)
            if not block.in_toc:
                repeated = entry.identity is not None and entry.identity in seen
                new_page = self._starts_page(block.index) and len(seen) >= 3
                prose = entry.identity is None and entry.page is None and len(block.text) > 200
                if repeated or new_page or prose:
                    return
            self._add_entry(entry, seen, whole=block.in_toc)
            self._result.roles[block.index] = Role.CONTENTS

    def _add_entry(self, entry: ContentsEntry, seen: set[tuple], whole: bool = False) -> None:
        entries = self._result.contents
        if entry.identity is None and entries and entries[-1].page is None and not whole:
            # The second line of a long title.
            entries[-1].title = f"{entries[-1].title} {entry.title}".strip()
            entries[-1].page = entry.page
            return
        entries.append(entry)
        if entry.identity:
            seen.add(entry.identity)

    def _block_entry(self, block: Paragraph) -> ContentsEntry:
        """A line of the contents. A Word list may number the lines: "1. I BOB ..."."""
        entry = self._contents_entry(block.index, block.full_text)
        if entry.identity is None and block.label:
            own = self._contents_entry(block.index, block.text)
            if own.identity is not None:
                return own
        return entry

    def _contents_entry(self, index: int, text: str) -> ContentsEntry:
        page = None
        if match := _TOC_PAGE.search(text):
            page, text = int(match.group(1)), text[: match.start()]
        text = text.strip(" \t\n.…_·")
        if heading := parse_heading(text):
            return ContentsEntry(
                index,
                heading.title,
                page,
                level=heading.level,
                numbers=heading.numbers,
                is_summary=heading.is_summary,
            )
        title = normalize(close_letters(text))
        key = next((key for key, name in self._names if name == title), None)
        key = key or self._similar_section(title)
        return ContentsEntry(index, text, page, key=key)

    # Headings

    def _find_headings(self) -> None:
        titles = {(e.level, e.numbers): _letters(e.title) for e in self._result.contents if e.level}
        plain: list[Heading] = []
        for block in self._blocks:
            if not isinstance(block, Paragraph) or self._result.roles[block.index] != Role.TEXT:
                continue
            heading = self._heading(block, titles)
            if heading:
                self._result.headings.append(heading)
                self._result.roles[block.index] = Role.HEADING
                if heading.numbers and not self._stands_out(block):
                    plain.append(heading)
        self._drop_mentions(plain)

    def _drop_mentions(self, plain: list[Heading]) -> None:
        """The introduction often lists the chapters. Only the real heading of each one is kept."""
        headings = self._result.headings
        for heading in plain:
            key = (heading.level, heading.numbers, heading.is_summary)
            same = [h for h in headings if (h.level, h.numbers, h.is_summary) == key]
            if any(h not in plain for h in same) or same[-1] is not heading:
                headings.remove(heading)
                self._result.roles[heading.index] = Role.TEXT

    @staticmethod
    def _stands_out(block: Paragraph) -> bool:
        return (
            _outline_level(block) is not None
            or block.is_bold
            or block.is_uppercase
            or block.format.alignment == "center"
        )

    def _heading(self, block: Paragraph, titles: dict[tuple, str]) -> Heading | None:
        text = block.full_text
        outline = _outline_level(block)
        if len(text) > 300 or parse_caption(text) or (outline is None and _is_list_item(text)):
            return None
        heading = parse_heading(text)
        if outline is not None:
            if self._match_section(block):
                return None
            heading = heading or Heading(-1, outline, (), "", text, True)
            heading.index = block.index
            return heading
        if heading is None:
            return None
        stands_out = self._stands_out(block)
        # The same title in the contents proves that a line without any emphasis is a heading.
        title = _letters(heading.title)
        listed = bool(title) and titles.get((heading.level, heading.numbers)) == title
        if not (stands_out or listed) and (
            len(text) > 150 or text.endswith(".") or heading.level > 1
        ):
            # "1.1 ..." without any emphasis is more often a list item or a sentence.
            return None
        heading.index, heading.confident = block.index, stands_out or listed
        return heading

    # Sections

    def _find_sections(self) -> None:
        chapters = [h.index for h in self._result.headings if h.level == 1]
        last_chapter = max(chapters, default=-1)
        found: dict[SectionKey, list[SectionStart]] = {}
        for block in self._blocks:
            if not isinstance(block, Paragraph) or self._result.roles[block.index] != Role.TEXT:
                continue
            match = self._match_section(block)
            if not match:
                continue
            key, exact = match
            after_main = key in (
                SectionKey.CONCLUSION,
                SectionKey.REFERENCES,
                SectionKey.APPENDICES,
            )
            if key == SectionKey.CONTENTS or (after_main and block.index < last_chapter):
                # "Xulosa" at the end of a chapter is not the conclusion of the work.
                self._result.roles[block.index] = Role.SUBHEADING
                continue
            found.setdefault(key, []).append(SectionStart(block.index, key, exact))
        for key, starts in found.items():
            exact_starts = [s for s in starts if s.exact]
            if key == SectionKey.ANNOTATION:
                chosen = exact_starts or starts  # One per language.
            elif exact_starts:
                chosen = exact_starts[:1]
            else:
                chosen = starts[-1:] if key == SectionKey.CONCLUSION else starts[:1]
            for start in chosen:
                self._result.roles[start.index] = Role.SECTION
                self._result.sections.append(start)
        self._result.sections.sort(key=lambda s: s.index)

    def _match_section(self, block: Paragraph) -> tuple[SectionKey, bool] | None:
        text = normalize(close_letters(block.text)).strip(" .:\"'«»“”")
        if not text or len(text.split()) > 10 or parse_heading(block.text):
            return None
        for key, name in self._names:
            if text == name:
                return key, True
        emphasis = block.is_bold or block.is_uppercase or block.format.alignment == "center"
        key = self._similar_section(text) if emphasis or _outline_level(block) else None
        return (key, False) if key else None

    def _similar_section(self, text: str) -> SectionKey | None:
        words = text.split()
        if not words or len(words) > 6:
            return None
        for key, name in self._names:
            if SequenceMatcher(None, text, name).ratio() >= 0.85:
                return key
        for key, name in self._names:
            stems = [word[:6] for word in name.split() if len(word) >= 6]
            if any(word.startswith(stem) for word in words for stem in stems):
                return key
        return None

    # Titles, zones, captions

    def _join_split_titles(self) -> None:
        """Attach the title typed on the line after "I BOB"."""
        unnumbered = {h.index: h for h in self._result.headings if not h.numbers}
        for heading in list(self._result.headings):
            if not heading.numbers or heading.is_summary:
                continue
            for block in self._blocks[heading.index + 1 : heading.index + 4]:
                emphasized = (
                    isinstance(block, Paragraph)
                    and self._result.roles[block.index] == Role.TEXT
                    and len(block.text) <= 200
                    and block.is_bold
                    and (block.format.alignment == "center" or block.is_uppercase)
                )
                # Both lines may have the Word style of a chapter.
                second = unnumbered.get(block.index)
                if second and heading.level == second.level == 1:
                    self._result.headings.remove(second)
                elif not emphasized:
                    break
                heading.title_lines.append(block.index)
                heading.title = f"{heading.title} {block.text}".strip()
                self._result.roles[block.index] = Role.SUBHEADING

    def _assign_zones(self) -> None:
        result = self._result
        starts: dict[int, SectionKey] = {s.index: s.key for s in result.sections}
        chapters = {h.index: h.numbers for h in result.main_chapters}
        for index in chapters:
            starts[index] = SectionKey.MAIN
        zone: SectionKey | None = SectionKey.TITLE
        if not starts:
            # Nothing was recognised: treat all but the first page as the text.
            first_break = (b.index for b in self._blocks if b.index and b.starts_page)
            starts = {next(first_break, 0): SectionKey.MAIN}
        chapter: int | None = None
        known = {numbers[0] for numbers in chapters.values() if numbers}
        paragraphs = {h.index: h.numbers[0] for h in result.headings if len(h.numbers) > 1}
        for index in range(len(self._blocks)):
            zone = starts.get(index, zone)
            if index in chapters:
                chapter = chapters[index][0] if chapters[index] else (chapter or 0) + 1
            elif known and paragraphs.get(index, chapter) not in known | {chapter}:
                # "2.1" without a chapter 2: the heading of that chapter was not recognised.
                chapter = paragraphs[index]
            if zone != SectionKey.MAIN:
                chapter = None
            result.zones[index] = zone
            result.chapters[index] = chapter
        # Numbered lines of the reference list look exactly like paragraph headings.
        outside = (SectionKey.TITLE, SectionKey.REFERENCES, SectionKey.APPENDICES)
        for heading in result.headings:
            if result.zones[heading.index] in outside and heading.level > 1:
                result.roles[heading.index] = Role.TEXT
        result.headings = [h for h in result.headings if result.roles[h.index] == Role.HEADING]

    def _find_captions(self) -> None:
        found: list[tuple[Caption, bool]] = []
        for block in self._blocks:
            if not isinstance(block, Paragraph) or self._result.roles[block.index] not in (
                Role.TEXT,
                Role.FIGURE,
                Role.EMPTY,
            ):
                continue
            text, in_box = block.full_text, False
            parsed = parse_caption(text)
            if not parsed:
                # Word puts the caption of a floating picture in a text box.
                text = next((line for line in block.box_lines if parse_caption(line)), "")
                parsed, in_box = parse_caption(text), True
            if not parsed:
                continue
            kind, numbers, prefix = parsed
            target = self._captioned_object(block, kind)
            short = len(text) <= 200 and not text.endswith((",", ";"))
            # A text box of its own sets a caption apart as emphasis does.
            emphasized = in_box or block.is_bold or block.format.alignment in ("center", "right")
            # A caption in a text box counts only beside its object.
            if not short or target is None and (in_box or not emphasized):
                continue
            rest = text[len(prefix) :]
            continued = bool(_CONTINUED.match(rest.translate(APOSTROPHES)))
            if not continued and _is_mention(rest, emphasized):
                continue
            caption = Caption(block.index, kind, numbers, prefix, target, continued, in_box)
            found.append((caption, emphasized))
        for caption, emphasized in found:
            if not emphasized and self._has_better_caption(caption, found):
                continue
            block, kind, target = self._blocks[caption.index], caption.kind, caption.object_index
            self._result.captions.append(caption)
            if self._result.roles[block.index] in (Role.TEXT, Role.EMPTY):
                self._result.roles[block.index] = Role.CAPTION
            if kind == "table" and target is not None and target > block.index:
                for between in range(block.index + 1, target):
                    if self._result.roles[between] == Role.TEXT:
                        self._result.roles[between] = Role.CAPTION

    @staticmethod
    def _has_better_caption(caption: Caption, found: list[tuple[Caption, bool]]) -> bool:
        """The same number near the same object twice: one of the lines only mentions it."""
        if caption.object_index is None or caption.continued:
            return False
        return any(
            emphasized
            and other.index != caption.index
            and (other.kind, other.numbers, other.object_index)
            == (caption.kind, caption.numbers, caption.object_index)
            for other, emphasized in found
        )

    def _captioned_object(self, block: Paragraph, kind: str) -> int | None:
        wanted = Role.TABLE if kind == "table" else Role.FIGURE
        if self._result.roles[block.index] == wanted:
            return block.index
        after = self._nearest(range(block.index + 1, len(self._blocks)), wanted)
        before = self._nearest(range(block.index - 1, -1, -1), wanted)
        return (after or before) if kind == "table" else (before or after)

    def _nearest(self, indexes: range, wanted: Role) -> int | None:
        skipped = 0
        for index in indexes:
            role = self._result.roles[index]
            if role == wanted:
                return index
            if role in (Role.HEADING, Role.SECTION):
                return None
            block: Block = self._blocks[index]
            if role == Role.EMPTY:
                continue
            skipped += 1
            if skipped > 2 or isinstance(block, Table) or len(block.text) > 200:
                return None
        return None

    def _mark_text_roles(self) -> None:
        for block in self._blocks:
            if not isinstance(block, Paragraph) or self._result.roles[block.index] != Role.TEXT:
                continue
            if block.has_math and len(block.text) < 40:
                role = Role.FORMULA
            elif block.share(lambda run: run.font.lower() in MONOSPACE) > 0.5:
                role = Role.CODE
            elif _NOTE.match(block.text):
                role = Role.NOTE
            elif block.is_bold and len(block.text) <= 150:
                role = Role.SUBHEADING
            else:
                continue
            self._result.roles[block.index] = role

    def _starts_page(self, index: int) -> bool:
        return starts_page(self._blocks, index)


def starts_page(blocks: list[Block], index: int) -> bool:
    """Whether the block, or the empty lines right before it, follow a page break."""
    while True:
        if blocks[index].starts_page:
            return True
        index -= 1
        if index < 0 or not isinstance(blocks[index], Paragraph) or not blocks[index].is_empty:
            return False


def _outline_level(block: Paragraph) -> int | None:
    if block.format.outline_level is not None and block.format.outline_level < 3:
        return block.format.outline_level + 1
    if match := re.match(r"heading ([1-3])$", block.style_name, re.IGNORECASE):
        return int(match.group(1))
    return None


def _is_blank(block: Block) -> bool:
    return isinstance(block, Paragraph) and block.is_empty


def _letters(text: str) -> str:
    return "".join(c for c in normalize(text) if c.isalnum())


def _is_mention(rest: str, emphasized: bool) -> bool:
    """Whether "3.1-jadval" begins a sentence, as in "3.1-jadval ma'lumotlari ko'rsatadiki".

    A title begins with a capital letter or after a full stop or a dash.
    """
    rest = rest.lstrip()
    if rest[:1] in (",", ";"):
        return True
    return rest[:1].islower() and (not emphasized or rest.endswith((".", ":", "!", "?")))


def _is_list_item(text: str) -> bool:
    return text.endswith((";", ","))
