"""Sections, contents and volume: whether the work is complete and in order."""

from collections.abc import Iterator

from docengine.document import Paragraph
from docengine.issues import Finding, Severity
from docengine.rules.base import Context
from docengine.rules.layout import begins_page
from docengine.structure import Role, normalize
from docengine.template import SectionKey

CONTENT_ROLES = {
    Role.TEXT,
    Role.TABLE,
    Role.FIGURE,
    Role.FORMULA,
    Role.CODE,
    Role.CAPTION,
    Role.CONTENTS,
}
# The rendered page may differ slightly from the one Word shows.
CONTENTS_PAGE_TOLERANCE = 2


class SectionRule:
    def check(self, context: Context) -> Iterator[Finding]:
        expected = context.config.sections or []
        structure = context.structure
        order = [section.key for section in expected]
        for section in expected:
            if section.required and not self._present(context, section.key):
                yield Finding("section", "section.missing", params={"section": section.key})

        reached = -1
        for start in structure.sections:
            position = order.index(start.key)
            if position < reached:
                params = {"section": start.key}
                yield Finding("section", "section.order", Severity.WARNING, start.index, params)
            reached = max(reached, position)

            section = expected[position]
            paragraph = context.document.blocks[start.index]
            params = {"section": start.key}
            if not start.exact:
                names = [name for variants in section.names.values() for name in variants]
                params_named = params | {"expected": names[0]}
                yield Finding(
                    "section", "section.name", Severity.UNCERTAIN, start.index, params_named
                )
            if (
                section.uppercase
                and isinstance(paragraph, Paragraph)
                and not paragraph.is_uppercase
            ):
                yield Finding(
                    "section", "section.not_uppercase", Severity.ERROR, start.index, params, True
                )
            if section.new_page and not begins_page(context, start.index):
                yield Finding(
                    "section", "section.new_page", Severity.ERROR, start.index, params, True
                )
        yield from self._empty(context)

    @staticmethod
    def _present(context: Context, key: SectionKey) -> bool:
        structure = context.structure
        if key == SectionKey.MAIN:
            return bool(structure.main_chapters)
        if key == SectionKey.TITLE:
            return any(
                zone == SectionKey.TITLE and role != Role.EMPTY
                for zone, role in zip(structure.zones, structure.roles, strict=True)
            )
        return structure.section(key) is not None

    @staticmethod
    def _empty(context: Context) -> Iterator[Finding]:
        """Report headings that have nothing written under them."""
        structure = context.structure
        levels = {start.index: 0 for start in structure.sections}
        levels |= {h.index: h.level for h in structure.headings if not h.is_summary}
        for index, level in levels.items():
            has_content = False
            for next_index in range(index + 1, len(structure.roles)):
                if levels.get(next_index, 9) <= max(level, 1):
                    break
                if structure.roles[next_index] in CONTENT_ROLES:
                    has_content = True
                    break
            if has_content:
                continue
            if level == 0:
                key = next(s.key for s in structure.sections if s.index == index)
                yield Finding("section", "section.empty", block=index, params={"section": key})
            else:
                yield Finding("heading", "heading.empty", block=index)


class TocRule:
    def check(self, context: Context) -> Iterator[Finding]:
        structure = context.structure
        entries = [entry for entry in structure.contents if entry.identity]
        if not entries:
            return
        blocks = context.document.blocks
        if not any(isinstance(b, Paragraph) and b.in_toc for b in blocks):
            yield Finding(
                "contents",
                "contents.manual",
                Severity.INFO,
                entries[0].index,
                {},
                auto_fixable=True,
            )

        found = {(start.key,): (start.index, "") for start in reversed(structure.sections)}
        found |= {
            (h.level, h.numbers, h.is_summary): (h.index, h.title)
            for h in reversed(structure.headings)
            if h.numbers
        }
        listed = {entry.identity for entry in entries}
        required = {s.key for s in context.config.sections or [] if s.required}
        for entry in entries:
            name = ".".join(map(str, entry.numbers))
            if entry.identity not in found:
                if entry.is_summary:
                    yield from self._missing_summary(context, entry.index, entry.numbers[0])
                    continue
                if entry.key in required:
                    continue  # SectionRule reports it.
                if entry.key:
                    key, params = "contents.section_not_in_text", {"section": entry.key}
                elif entry.level > 1 and (1, entry.numbers[:1], False) not in found:
                    continue  # The chapter itself is missing, which is reported already.
                else:
                    key = "contents.not_in_text"
                    params = {"level": entry.level, "number": name}
                yield Finding("contents", key, block=entry.index, params=params)
                continue
            index, title = found[entry.identity]
            if entry.page is None:
                yield Finding("contents", "contents.no_page", Severity.WARNING, entry.index)
            elif (printed := context.printed_page(index)) and abs(
                printed - entry.page
            ) > CONTENTS_PAGE_TOLERANCE:
                params = {"expected": printed, "actual": entry.page}
                yield Finding(
                    "contents", "contents.page_mismatch", Severity.UNCERTAIN, entry.index, params
                )
            automatic = isinstance(blocks[entry.index], Paragraph) and blocks[entry.index].in_toc
            same = _letters(title) == _letters(entry.title)
            # Automatic contents list a title typed on two lines as two entries.
            if automatic and _letters(title).startswith(_letters(entry.title)):
                same = True
            if entry.level and not same:
                yield Finding(
                    "contents",
                    "contents.title_mismatch",
                    Severity.WARNING,
                    entry.index,
                    {"number": name},
                )

        for heading in structure.headings:
            identity = (heading.level, heading.numbers, heading.is_summary)
            if not heading.numbers or not heading.confident:
                continue
            if heading.level <= 2 and identity not in listed:
                params = {"number": ".".join(map(str, heading.numbers))}
                if not heading.is_summary:
                    yield Finding(
                        "contents", "contents.missing_entry", block=heading.index, params=params
                    )

    @staticmethod
    def _missing_summary(context: Context, index: int, chapter: int) -> Iterator[Finding]:
        structure = context.structure
        if chapter not in {h.numbers[0] for h in structure.main_chapters if h.numbers}:
            return  # The whole chapter is missing, and that is reported already.
        for block in context.document.blocks:
            if structure.chapters[block.index] == chapter and isinstance(block, Paragraph):
                short = len(block.text) < 100 and block.index != index
                if short and any(w in normalize(block.text) for w in ("xulosa", "хулоса", "вывод")):
                    return
        params = {"number": str(chapter)}
        yield Finding("contents", "contents.summary_not_in_text", Severity.UNCERTAIN, index, params)


class VolumeRule:
    def check(self, context: Context) -> Iterator[Finding]:
        volume, structure = context.config.volume, context.structure
        chapters = len(structure.main_chapters)
        if volume.min_chapters and chapters < volume.min_chapters:
            params = {"expected": volume.min_chapters, "actual": chapters}
            yield Finding("volume", "volume.chapters", params=params)

        excluded = set(volume.excluded_sections or [])
        pages = context.zone_pages(key for key in SectionKey if key not in excluded)
        if pages is None:
            return
        if volume.max_pages and pages > volume.max_pages:
            params = {"expected": volume.max_pages, "actual": pages}
            yield Finding("volume", "volume.too_long", params=params)
        elif volume.min_pages and pages < volume.min_pages:
            params = {"expected": volume.min_pages, "actual": pages}
            yield Finding("volume", "volume.too_short", params=params)
        elif volume.max_pages:
            params = {"expected": volume.max_pages, "actual": pages}
            yield Finding("volume", "volume.pages", Severity.INFO, params=params)

        for section in context.config.sections or []:
            start = structure.section(section.key)
            actual = context.zone_pages([section.key])
            if start is None or not actual:
                continue
            for key, limit, wrong in (
                ("volume.section_too_long", section.max_pages, lambda a, e: a > e),
                ("volume.section_too_short", section.min_pages, lambda a, e: a < e),
            ):
                if limit and wrong(actual, limit):
                    # One page of difference may come from the approximate page count.
                    sure = abs(actual - limit) > 1
                    yield Finding(
                        "volume",
                        key,
                        Severity.ERROR if sure else Severity.UNCERTAIN,
                        start.index,
                        {"section": section.key, "expected": limit, "actual": actual},
                    )


def _letters(text: str) -> str:
    """The title without a final number, which may be a page number of typed contents."""
    return "".join(c for c in normalize(text) if c.isalnum()).rstrip("0123456789")
