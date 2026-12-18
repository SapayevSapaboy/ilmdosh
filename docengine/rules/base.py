from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Protocol

from docengine.document import Document, Paragraph
from docengine.issues import Finding
from docengine.structure import Role, Structure
from docengine.template import SectionKey, TemplateConfig

# The sections the student writes as running text.
TEXT_ZONES = (
    SectionKey.ANNOTATION,
    SectionKey.INTRODUCTION,
    SectionKey.MAIN,
    SectionKey.CONCLUSION,
)


@dataclass(frozen=True)
class PageMap:
    """Approximate physical page on which every block begins."""

    pages: dict[int, int]
    total: int


@dataclass(frozen=True)
class Context:
    document: Document
    structure: Structure
    config: TemplateConfig
    pages: PageMap | None = None

    def paragraphs(self, zones: Iterable[SectionKey], *roles: Role) -> Iterator[Paragraph]:
        wanted = set(zones)
        for block in self.document.blocks:
            if (
                isinstance(block, Paragraph)
                and self.structure.roles[block.index] in roles
                and self.structure.zones[block.index] in wanted
            ):
                yield block

    def page(self, index: int) -> int | None:
        return self.pages.pages.get(index) if self.pages else None

    def printed_page(self, index: int) -> int | None:
        """The page number the document itself would print."""
        page = self.page(index)
        if page is None:
            return None
        section = self.document.blocks[index].section
        while section >= 0:
            start = self.document.sections[section].number_start
            first = next((b.index for b in self.document.blocks if b.section == section), None)
            first_page = self.page(first) if first is not None else None
            if start is not None and first_page is not None:
                return start + page - first_page
            section -= 1
        return page

    def zone_pages(self, zones: Iterable[SectionKey]) -> int | None:
        """How many pages the given sections take."""
        if self.pages is None:
            return None
        wanted = set(zones)
        covered: set[int] = set()
        previous: int | None = None
        for index, zone in enumerate(self.structure.zones):
            page = self.page(index)
            if zone not in wanted or page is None:
                previous = None
                continue
            if self.structure.roles[index] == Role.EMPTY:
                continue
            # A long paragraph may run over a whole page where no block begins.
            covered.update(range(previous if previous is not None else page, page + 1))
            previous = page
        return len(covered)


class Rule(Protocol):
    def check(self, context: Context) -> Iterator[Finding]: ...


def differs(actual: float | None, expected: float | None, tolerance: float) -> bool:
    if expected is None or actual is None:
        return False
    return abs(actual - expected) > tolerance


def show(value: float) -> float | int:
    """Round a measurement for a message: 12.0 becomes 12."""
    rounded = round(value, 2)
    return int(rounded) if rounded == int(rounded) else rounded
