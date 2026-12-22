"""Reads a DOCX into a flat list of blocks with their effective formatting."""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from lxml import etree

from docengine.numbering import Numbering
from docengine.package import MC, A, DocxPackage, M, W
from docengine.sections import (
    effective_references,
    gutter_side,
    has_title_page,
    section_elements,
)
from docengine.styles import TWIPS_PER_MM, ParagraphFormat, RunFormat, StyleSheet

BLOCK_WRAPPERS = {W + tag for tag in ("sdt", "sdtContent", "ins", "moveTo", "customXml")}
INLINE_WRAPPERS = BLOCK_WRAPPERS | {
    W + tag for tag in ("smartTag", "hyperlink", "fldSimple", "dir", "bdo")
}
PICTURE = "{http://schemas.openxmlformats.org/drawingml/2006/picture}pic"
IMAGE_DATA = "{urn:schemas-microsoft-com:vml}imagedata"


@dataclass(frozen=True)
class Run:
    text: str
    format: RunFormat

    @property
    def font(self) -> str:
        mostly_ascii = sum(c.isascii() for c in self.text) * 2 >= len(self.text)
        return self.format.ascii_font if mostly_ascii else self.format.other_font


@dataclass
class Paragraph:
    index: int
    section: int
    label: str
    format: ParagraphFormat
    style_name: str
    text: str = ""
    runs: list[Run] = field(default_factory=list)
    footnotes: list[str] = field(default_factory=list)
    has_figure: bool = False
    has_math: bool = False
    # Lines of the text boxes anchored here, such as the caption of a floating picture.
    box_lines: list[str] = field(default_factory=list)
    in_toc: bool = False
    in_list: bool = False
    starts_page: bool = False
    # Word itself put this paragraph at the top of a page when it last saved the file.
    shown_at_page_top: bool = False

    @property
    def full_text(self) -> str:
        """The text as Word shows it, with the automatic number."""
        return f"{self.label} {self.text}".strip()

    @property
    def is_empty(self) -> bool:
        return not self.full_text and not self.has_figure and not self.has_math

    def share(self, predicate: Callable[[Run], bool]) -> float:
        """Share of visible characters whose run satisfies the predicate."""
        total = matched = 0
        for run in self.runs:
            size = len("".join(run.text.split()))
            total += size
            matched += size if predicate(run) else 0
        return matched / total if total else 0.0

    @property
    def is_bold(self) -> bool:
        return self.share(lambda run: run.format.bold) > 0.8

    @property
    def is_uppercase(self) -> bool:
        letters = [(c, run.format.caps) for run in self.runs for c in run.text if c.isalpha()]
        upper = sum(caps or c.isupper() for c, caps in letters)
        return bool(letters) and upper >= 0.95 * len(letters)


@dataclass
class Table:
    index: int
    section: int
    rows: list[list[str]]
    has_figure: bool = False
    starts_page: bool = False


Block = Paragraph | Table


@dataclass(frozen=True)
class PageSection:
    width_mm: float | None
    height_mm: float | None
    margins_mm: dict[str, float]
    number_start: int | None
    title_page: bool
    # Place of the page number, such as "bottom-center"; None when there is no number.
    number_position: str | None
    first_page_number_position: str | None

    @property
    def is_landscape(self) -> bool:
        return bool(self.width_mm and self.height_mm and self.width_mm > self.height_mm)


@dataclass
class Document:
    blocks: list[Block]
    sections: list[PageSection]
    footnotes: dict[str, Paragraph]


def read_document(package: DocxPackage) -> Document:
    return _Reader(package).read()


def body_blocks(document: etree._Element) -> Iterator[etree._Element]:
    """Paragraph and table elements in the order of Document.blocks."""
    return _blocks(document.find(W + "body"))


class _Reader:
    def __init__(self, package: DocxPackage) -> None:
        self._package = package
        self._styles = StyleSheet(package)
        self._numbering = Numbering(package.related("numbering"))
        self._section_elements = section_elements(package.document)
        self._section = 0
        self._break_pending = False
        self._fields: list[str] = []

    def read(self) -> Document:
        blocks: list[Block] = []
        for element in body_blocks(self._package.document):
            if element.tag == W + "tbl":
                blocks.append(self._table(element, len(blocks)))
            else:
                blocks.append(self._paragraph(element, len(blocks)))
                if element.find(f"{W}pPr/{W}sectPr") is not None:
                    self._next_section()
        return Document(blocks, self._page_sections(), self._footnotes())

    def _next_section(self) -> None:
        self._section += 1
        if self._section < len(self._section_elements):
            kind = self._section_elements[self._section].find(W + "type")
            if kind is None or kind.get(W + "val") != "continuous":
                self._break_pending = True

    def _take_pending_break(self) -> bool:
        pending, self._break_pending = self._break_pending, False
        return pending

    def _table(self, element: etree._Element, index: int) -> Table:
        rows = [
            [
                " ".join("".join(t.text or "" for t in p.iter(W + "t")) for p in cell.iter(W + "p"))
                for cell in row.iterchildren(W + "tc")
            ]
            for row in element.iterchildren(W + "tr")
        ]
        return Table(
            index, self._section, rows, _has_figure(element), starts_page=self._take_pending_break()
        )

    def _paragraph(self, element: etree._Element, index: int) -> Paragraph:
        style = self._styles.paragraph_style(element)
        num_pr = element.find(f"{W}pPr/{W}numPr")
        if num_pr is None:
            num_pr = self._styles.style_numbering(style)
        label, level_properties = self._numbering.next(num_pr)
        paragraph = Paragraph(
            index=index,
            section=self._section,
            label=label,
            format=self._styles.paragraph_format(element, level_properties),
            style_name=self._styles.style_name(style),
            in_toc=self._in_toc(),
            in_list=bool(label) or level_properties is not None,
        )
        paragraph.starts_page = self._take_pending_break() or paragraph.format.page_break_before

        for item in inline_content(element):
            if item.tag != W + "r":
                paragraph.has_math = True
                continue
            text = self._read_run(item, paragraph)
            run_format = self._styles.run_format(element, item)
            if text and not run_format.hidden:
                paragraph.text += text
                paragraph.runs.append(Run(text, run_format))
        paragraph.text = paragraph.text.strip()
        return paragraph

    def _read_run(self, run: etree._Element, paragraph: Paragraph) -> str:
        text = ""
        for child in run:
            if child.tag in (W + "drawing", W + "pict", MC + "AlternateContent"):
                paragraph.box_lines += _box_lines(child)
            if child.tag == W + "t":
                text += child.text or ""
            elif child.tag == W + "tab":
                text += "\t"
            elif child.tag == W + "noBreakHyphen":
                text += "-"
            elif child.tag in (W + "br", W + "cr"):
                if child.get(W + "type") != "page":
                    text += "\n"
                elif (paragraph.text + text).strip() or paragraph.has_figure:
                    self._break_pending = True
                else:
                    paragraph.starts_page = True
            elif child.tag == W + "lastRenderedPageBreak":
                if not (paragraph.text + text).strip():
                    paragraph.shown_at_page_top = True
            elif child.tag == W + "footnoteReference":
                paragraph.footnotes.append(child.get(W + "id", ""))
            elif child.tag == W + "fldChar":
                if child.get(W + "fldCharType") == "begin":
                    self._fields.append("")
                elif child.get(W + "fldCharType") == "end" and self._fields:
                    self._fields.pop()
            elif child.tag == W + "instrText" and self._fields:
                self._fields[-1] += child.text or ""
                paragraph.in_toc = paragraph.in_toc or self._in_toc()
            elif _has_figure(child):
                paragraph.has_figure = True
            elif _is_equation(child):
                paragraph.has_math = True
        return text

    def _in_toc(self) -> bool:
        return any(code.strip().upper().startswith("TOC") for code in self._fields)

    def _footnotes(self) -> dict[str, Paragraph]:
        notes: dict[str, Paragraph] = {}
        root = self._package.related("footnotes")
        if root is None:
            return notes
        for note in root.iterchildren(W + "footnote"):
            paragraphs = [self._paragraph(p, -1) for p in note.iterchildren(W + "p")]
            if note.get(W + "type", "normal") != "normal" or not paragraphs:
                continue
            first = paragraphs[0]
            first.text = " ".join(p.text for p in paragraphs).strip()
            first.runs = [run for p in paragraphs for run in p.runs]
            notes[note.get(W + "id", "")] = first
        return notes

    def _page_sections(self) -> list[PageSection]:
        sections: list[PageSection] = []
        references = effective_references(self._section_elements)
        settings = self._package.related("settings")
        for element, used in zip(self._section_elements, references, strict=True):
            numbers = {
                slot: self._number_position(self._package.related_by_id(relation_id), slot[0])
                for slot, relation_id in used.items()
            }
            size, margins = element.find(W + "pgSz"), element.find(W + "pgMar")
            number = element.find(W + "pgNumType")
            start = number.get(W + "start", "") if number is not None else ""
            sides = {side: _mm(margins, side) for side in ("top", "bottom", "left", "right")}
            # The page shows the gutter as a part of the margin on its side.
            side = gutter_side(settings, element)
            if sides[side] is not None:
                sides[side] += _mm(margins, "gutter") or 0
            sections.append(
                PageSection(
                    width_mm=_mm(size, "w"),
                    height_mm=_mm(size, "h"),
                    margins_mm={side: mm for side, mm in sides.items() if mm is not None},
                    number_start=int(start) if start.isdigit() else None,
                    title_page=has_title_page(element),
                    number_position=numbers.get(("footer", "default"))
                    or numbers.get(("header", "default")),
                    first_page_number_position=numbers.get(("footer", "first"))
                    or numbers.get(("header", "first")),
                )
            )
        return sections

    def _number_position(self, part: etree._Element | None, place: str) -> str | None:
        if part is None:
            return None
        for paragraph in part.iter(W + "p"):
            codes = [element.text or "" for element in paragraph.iter(W + "instrText")]
            codes += [element.get(W + "instr", "") for element in paragraph.iter(W + "fldSimple")]
            if not any(re.match(r"\s*PAGE\b", code) for code in codes):
                continue
            frame = paragraph.find(f"{W}pPr/{W}framePr")
            alignment = frame.get(W + "xAlign") if frame is not None else None
            if alignment is None:
                alignment = self._styles.paragraph_format(paragraph).alignment
            tabs = len(paragraph.findall(f".//{W}r/{W}tab"))
            if alignment in ("left", "justify") and tabs:
                # The default tab stops of a header or footer: centre, then right.
                alignment = "center" if tabs == 1 else "right"
            alignment = {"justify": "left"}.get(alignment, alignment)
            return f"{'top' if place == 'header' else 'bottom'}-{alignment}"
        return None


def _blocks(parent: etree._Element) -> Iterator[etree._Element]:
    for child in parent:
        if child.tag in (W + "p", W + "tbl"):
            yield child
        elif child.tag in BLOCK_WRAPPERS:
            yield from _blocks(child)


def inline_content(parent: etree._Element) -> Iterator[etree._Element]:
    """Runs and formulas of a paragraph, without deleted text and text boxes."""
    for child in parent:
        if child.tag in (W + "r", M + "oMath", M + "oMathPara"):
            yield child
        elif child.tag in INLINE_WRAPPERS:
            yield from inline_content(child)


def _has_figure(element: etree._Element) -> bool:
    """Pictures, charts, diagrams and grouped shapes, but not a lone decorative shape."""
    if element.tag not in (
        W + "drawing",
        W + "pict",
        W + "object",
        MC + "AlternateContent",
        W + "tbl",
    ):
        return False
    for picture in element.iter(PICTURE, IMAGE_DATA):
        holder = next(picture.iterancestors(W + "object"), None)
        if holder is None or not _is_equation(holder):
            return True
    return any(
        data.get("uri", "").rsplit("/", 1)[-1] in ("chart", "diagram", "wordprocessingGroup")
        for data in element.iter(A + "graphicData")
    )


def _box_lines(element: etree._Element) -> list[str]:
    """Paragraphs of text boxes, each once: Word also keeps an older copy of a box."""
    lines = []
    for box in element.iter(W + "txbxContent"):
        if any(a.tag in (MC + "Fallback", W + "txbxContent") for a in box.iterancestors()):
            continue
        for paragraph in box.iter(W + "p"):
            text = "".join(t.text or "" for t in paragraph.iter(W + "t")).strip()
            if text:
                lines.append(text)
    return lines


def _is_equation(element: etree._Element) -> bool:
    """A formula of MathType or of the old Equation Editor, which is stored with its picture."""
    return element.tag == W + "object" and any(
        (child.get("ProgID") or "").startswith("Equation")
        for child in element.iter()
        if isinstance(child.tag, str) and child.tag.endswith("}OLEObject")
    )


def _mm(element: etree._Element | None, name: str) -> float | None:
    try:
        return float(element.get(W + name)) / TWIPS_PER_MM if element is not None else None
    except (TypeError, ValueError):
        return None
