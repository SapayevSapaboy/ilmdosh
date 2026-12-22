"""Page setup, body text and headings."""

from collections import Counter
from collections.abc import Iterator
from typing import Any

from docengine.document import Paragraph, Run
from docengine.issues import Finding, Severity
from docengine.numbering import to_roman
from docengine.rules.base import TEXT_ZONES, Context, differs, show
from docengine.structure import MONOSPACE, SYMBOL_FONTS, Heading, Role, normalize, starts_page
from docengine.template import Heading as HeadingFormat

# Letters of both alphabets that look the same, as in "I BOB" typed with a Cyrillic "В".
_SAME_LETTERS = str.maketrans("бвоісх", "bboicx")
PAGE_SIZES_MM = {"A4": (210, 297)}
MARGIN_TOLERANCE_MM = 1
SIZE_TOLERANCE_MM = 2
INDENT_TOLERANCE_MM = 1
SPACING_TOLERANCE = 0.03
POINT_TOLERANCE = 0.5
# A few symbols in another font inside a paragraph are not a mistake.
MISMATCH_SHARE = 0.2


class PageRule:
    def check(self, context: Context) -> Iterator[Finding]:
        page = context.config.page
        blocks = context.document.blocks
        for number, section in enumerate(context.document.sections):
            first = next((b.index for b in blocks if b.section == number), None)
            if first is None:
                continue
            if page.size and section.width_mm and section.height_mm:
                actual = sorted((section.width_mm, section.height_mm))
                expected = PAGE_SIZES_MM[page.size]
                if any(differs(a, e, SIZE_TOLERANCE_MM) for a, e in zip(actual, expected)):  # noqa: B905
                    params = {
                        "expected": page.size,
                        "actual": f"{round(section.width_mm)}x{round(section.height_mm)} mm",
                    }
                    yield Finding("page", "page.size", block=first, params=params)
            if section.is_landscape:
                continue  # The sides of a rotated page swap, so they are not comparable.
            for side in ("top", "bottom", "left", "right"):
                expected_mm = getattr(page.margins, f"{side}_mm")
                actual_mm = section.margins_mm.get(side)
                if differs(actual_mm, expected_mm, MARGIN_TOLERANCE_MM):
                    params = {
                        "side": side,
                        "expected": show(expected_mm),
                        "actual": show(round(actual_mm, 1)),
                    }
                    yield Finding(
                        "page", "page.margin", block=first, params=params, auto_fixable=True
                    )
        yield from self._page_numbers(context)

    def _page_numbers(self, context: Context) -> Iterator[Finding]:
        page = context.config.page
        sections, blocks = context.document.sections, context.document.blocks
        key = page.number_from_section
        start = context.structure.section(key) if key else None
        first = start.index if start else 0
        if page.number_position is None or not blocks or not sections:
            return

        # Without its first section it is not known where the numbers must begin.
        fixable = start is not None or key is None
        first_section = blocks[first].section
        positions = {s.number_position for s in sections[first_section:]}
        if None in positions:
            params = {"expected": page.number_position}
            yield Finding("page", "page.number_missing", params=params, auto_fixable=fixable)
        for actual in sorted(p for p in positions if p and p != page.number_position):
            params = {"expected": page.number_position, "actual": actual}
            yield Finding("page", "page.number_position", params=params, auto_fixable=fixable)
        if start is None:
            return

        if self._shown_before(context, first, first_section):
            params = {"section": key}
            yield Finding(
                "page", "page.number_too_early", Severity.WARNING, params=params, auto_fixable=True
            )
        printed = context.printed_page(first)
        if page.number_from_value and printed and printed != page.number_from_value:
            params = {"section": key, "expected": page.number_from_value, "actual": printed}
            yield Finding("page", "page.number_start", Severity.WARNING, first, params, True)

    @staticmethod
    def _shown_before(context: Context, first: int, first_section: int) -> bool:
        blocks, sections = context.document.blocks, context.document.sections
        if any(s.number_position and not s.title_page for s in sections[:first_section]):
            return True
        own = sections[first_section]
        if not own.number_position:
            return False
        breaks = sum(
            block.starts_page
            for block in blocks[:first]
            if block.section == first_section and block.index > 0
        )
        begins_here = not any(b.section == first_section for b in blocks[:first])
        hidden_pages = 1 if own.title_page and not own.first_page_number_position else 0
        return not begins_here and breaks + 1 > hidden_pages


class BodyTextRule:
    def check(self, context: Context) -> Iterator[Finding]:
        body = context.config.body
        for paragraph in context.paragraphs(TEXT_ZONES, Role.TEXT, Role.SUBHEADING):
            is_text = context.structure.roles[paragraph.index] == Role.TEXT
            yield from _font(paragraph, "text", body.font, body.size_pt)
            yield from self._spacing(paragraph, body.line_spacing)
            # A short line may be a list item or an address, so its position is not judged.
            if not is_text or len(paragraph.text) < 100:
                continue
            if body.alignment and paragraph.format.alignment != body.alignment:
                params = {"expected": body.alignment, "actual": paragraph.format.alignment}
                yield _fixable("text", "text.alignment", paragraph, params)
            indent = paragraph.format.first_line_mm
            if not paragraph.in_list and differs(
                indent, body.first_line_indent_mm, INDENT_TOLERANCE_MM
            ):
                params = {
                    "expected": show(body.first_line_indent_mm or 0),
                    "actual": show(round(indent, 1)),
                }
                yield _fixable("text", "text.indent", paragraph, params)

    @staticmethod
    def _spacing(paragraph: Paragraph, expected: float | None) -> Iterator[Finding]:
        if expected is None:
            return
        exact, multiple = paragraph.format.line_exact_pt, paragraph.format.line_spacing
        if exact is not None:
            params = {"expected": show(expected), "actual": show(exact)}
            yield _fixable("text", "text.line_spacing_exact", paragraph, params)
        elif differs(multiple, expected, SPACING_TOLERANCE):
            params = {"expected": show(expected), "actual": show(multiple or 0)}
            yield _fixable("text", "text.line_spacing", paragraph, params)


class HeadingRule:
    def check(self, context: Context) -> Iterator[Finding]:
        formats = context.config.headings
        chapters = {h.index for h in context.structure.main_chapters}
        levels = {1: formats.level1, 2: formats.level2, 3: formats.level3}
        for heading in context.structure.headings:
            paragraph = context.document.blocks[heading.index]
            if not isinstance(paragraph, Paragraph):
                continue
            if not heading.confident:
                yield Finding("heading", "heading.unsure", Severity.UNCERTAIN, heading.index)
                continue
            expected = levels[heading.level]
            for index in (heading.index, *heading.title_lines):
                yield from required_font(context, index, "heading", expected.font, expected.size_pt)
            # "ATAMALAR" between numbered chapters is a title of its own kind.
            if not heading.is_summary and (heading.level > 1 or heading.index in chapters):
                yield from self._format(context, heading, paragraph, expected)
        for start in context.structure.sections:
            # "KIRISH" and the like are written as the chapters are.
            level1 = formats.level1
            yield from required_font(context, start.index, "heading", level1.font, level1.size_pt)
        yield from self._sequence(context)

    @staticmethod
    def _format(
        context: Context, heading: Heading, paragraph: Paragraph, expected: HeadingFormat
    ) -> Iterator[Finding]:
        if expected.bold is not None and paragraph.is_bold != expected.bold:
            key = "heading.not_bold" if expected.bold else "heading.bold"
            yield _fixable("heading", key, paragraph, {"level": heading.level})
        if expected.uppercase and not paragraph.is_uppercase:
            yield _fixable("heading", "heading.not_uppercase", paragraph, {"level": heading.level})
        for side in ("before", "after"):
            wanted = getattr(expected, f"space_{side}_pt")
            line = paragraph
            if side == "after" and heading.title_lines:
                # The space after a title typed on several lines is under the last of them.
                line = context.document.blocks[heading.title_lines[-1]]
            actual = getattr(line.format, f"{side}_pt")
            if differs(actual, wanted, POINT_TOLERANCE):
                params = {"level": heading.level, "expected": show(wanted), "actual": show(actual)}
                yield _fixable("heading", f"heading.space_{side}", line, params)
        if expected.new_page and not begins_page(context, heading.index):
            yield _fixable("heading", "heading.new_page", paragraph, {"level": heading.level})
        if expected.numbering and heading.numbers:
            chapter = heading.numbers[0]
            wanted = expected.numbering.format(
                roman=to_roman(chapter), chapter=chapter, index=heading.numbers[-1]
            )
            # The documents themselves write both "I bob" and "I. BOB".
            if _bare(heading.prefix) != _bare(wanted):
                params = {"level": heading.level, "expected": wanted}
                yield Finding("heading", "heading.numbering", block=heading.index, params=params)

    @staticmethod
    def _sequence(context: Context) -> Iterator[Finding]:
        """Report skipped and repeated numbers."""
        counters: dict[tuple[int, ...], int] = {}
        for heading in context.structure.headings:
            if heading.is_summary or not heading.numbers or not heading.confident:
                continue
            *parent, number = heading.numbers
            expected = counters.get(tuple(parent), 0) + 1
            counters[tuple(parent)] = number
            chapter = context.structure.chapters[heading.index]
            if parent and chapter and parent[0] != chapter:
                expected_numbers = [chapter, *heading.numbers[1:]]
            elif number != expected:
                expected_numbers = [*parent, expected]
            else:
                continue
            params: dict[str, Any] = {
                "expected": ".".join(map(str, expected_numbers)),
                "actual": ".".join(map(str, heading.numbers)),
            }
            yield Finding("heading", "heading.sequence", Severity.WARNING, heading.index, params)


def begins_page(context: Context, index: int) -> bool:
    """Whether the block opens a page, by a page break or as Word or LibreOffice show it."""
    blocks = context.document.blocks
    if index == 0 or starts_page(blocks, index):
        return True
    previous = next(
        (b for b in reversed(blocks[:index]) if not isinstance(b, Paragraph) or not b.is_empty),
        None,
    )
    if previous is None:
        return True
    if any(
        isinstance(b, Paragraph) and b.shown_at_page_top
        for b in blocks[previous.index + 1 : index + 1]
    ):
        return True
    page, previous_page = context.page(index), context.page(previous.index)
    return page is not None and previous_page is not None and page > previous_page


def required_font(
    context: Context, index: int, kind: str, font: str | None, size_pt: float | None
) -> Iterator[Finding]:
    """The font that the template names, or a hint where it names none.

    Where the requirement is silent, a font that differs from the text is neither called a
    mistake nor changed.
    """
    paragraph, body = context.document.blocks[index], context.config.body
    if not isinstance(paragraph, Paragraph):
        return
    yield from _font(paragraph, kind, font, size_pt)
    missing = (None if font else body.font, None if size_pt else body.size_pt)
    for finding in _font(paragraph, kind, *missing):
        problem = finding.message_key.rpartition(".")[2]
        yield Finding(
            kind, f"{kind}.other_{problem}", Severity.UNCERTAIN, index, params=finding.params
        )


def _font(
    paragraph: Paragraph, kind: str, font: str | None, size_pt: float | None
) -> Iterator[Finding]:
    def wrong_font(run: Run) -> bool:
        # Symbols and words of program code keep their own font.
        name = run.font.casefold()
        return name != (font or "").casefold() and name not in MONOSPACE | SYMBOL_FONTS

    def wrong_size(run: Run) -> bool:
        return not run.format.raised and differs(run.format.size_pt, size_pt, 0.25)

    if font and paragraph.share(wrong_font) > MISMATCH_SHARE:
        actual = _most_common(paragraph, wrong_font, lambda run: run.font)
        yield _fixable(kind, f"{kind}.font", paragraph, {"expected": font, "actual": actual})
    if size_pt and paragraph.share(wrong_size) > MISMATCH_SHARE:
        actual = _most_common(paragraph, wrong_size, lambda run: show(run.format.size_pt))
        params = {"expected": show(size_pt), "actual": actual}
        yield _fixable(kind, f"{kind}.size", paragraph, params)


def _most_common(paragraph: Paragraph, matches, value) -> Any:
    sizes: Counter = Counter()
    for run in paragraph.runs:
        if matches(run):
            sizes[value(run)] += len(run.text)
    return sizes.most_common(1)[0][0]


def _fixable(kind: str, key: str, paragraph: Paragraph, params: dict[str, Any]) -> Finding:
    return Finding(kind, key, block=paragraph.index, params=params, auto_fixable=True)


def _bare(text: str) -> str:
    return (
        "".join(c for c in normalize(text) if c.isalnum() or c == ".")
        .strip(".")
        .translate(_SAME_LETTERS)
        .replace(".bob", "bob")
    )
