"""The plan of a work: chapters and their paragraphs, as data and as a text to edit."""

import re

from app.services.plans.answers import OutlineChapter
from docengine.numbering import to_roman
from docengine.structure import parse_heading

Outline = list[OutlineChapter]

CHAPTERS = range(2, 6)
PARAGRAPHS = range(2, 7)
MAX_TITLE = 250

_LEADING_DOTS = re.compile(r"^[\s.:–—-]+")
# Sections that the document adds itself.
_OTHER = re.compile(
    r"^(kirish|xulosa|mundarija|foydalanilgan|adabiyot|ilova|кириш|хулоса|мундарижа|фойдаланилган|"
    r"адабиёт|илова|введение|заключение|содержание|список|приложени|introduction|conclusion|"
    r"contents|references|appendi)",
    re.IGNORECASE,
)


class OutlineError(Exception):
    """The text of the student is not a plan. Codes: shape, chapters, paragraphs, title."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def paragraph_numbers(outline: Outline) -> list[str]:
    return [
        f"{number}.{index}"
        for number, chapter in enumerate(outline, 1)
        for index in range(1, len(chapter.paragraphs) + 1)
    ]


def outline_text(outline: Outline, word: str) -> str:
    """The plan as the student sees and edits it. `word` is "bob", "глава" and so on."""
    blocks = []
    for number, chapter in enumerate(outline, 1):
        lines = [f"{chapter_label(number, word)}. {chapter.title}"]
        lines += [f"{number}.{i}. {title}" for i, title in enumerate(chapter.paragraphs, 1)]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def chapter_label(number: int, word: str) -> str:
    """Such as "I bob", and "Глава I" where the word comes first."""
    roman = to_roman(number)
    return f"{roman} {word}" if word in ("bob", "боб") else f"{word.capitalize()} {roman}"


def parse_outline(text: str) -> Outline:
    """Read a plan edited by the student. Numbers are counted again, so any of them is fine."""
    outline: Outline = []
    for line in filter(None, map(str.strip, text.splitlines())):
        heading = parse_heading(line)
        if heading is None:
            if _OTHER.match(line):
                continue
            raise OutlineError("shape")
        title = _LEADING_DOTS.sub("", heading.title)
        if not title or len(title) > MAX_TITLE:
            raise OutlineError("title")
        if heading.level == 1:
            outline.append(OutlineChapter(title=title, paragraphs=[]))
        elif heading.level == 2 and outline:
            outline[-1].paragraphs.append(title)
        else:
            raise OutlineError("shape")
    if len(outline) not in CHAPTERS:
        raise OutlineError("chapters")
    if any(len(chapter.paragraphs) not in PARAGRAPHS for chapter in outline):
        raise OutlineError("paragraphs")
    return outline
