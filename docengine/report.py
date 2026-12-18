"""Lays out reports as PDF or DOCX. All texts come translated from the caller."""

import io
from dataclasses import dataclass, field

from docx import Document as new_document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

from docengine.rendering import convert_to_pdf

COLUMN_WIDTHS_MM = (10, 26, 82, 62)


@dataclass(frozen=True)
class ReportRow:
    severity: str
    message: str
    places: str


@dataclass(frozen=True)
class ReportContent:
    title: str
    # Pairs such as ("OTM", "...").
    details: list[tuple[str, str]]
    # Shown in a highlighted block before everything else.
    incomplete_title: str | None
    incomplete: list[str] = field(default_factory=list)
    table_title: str = ""
    table_header: tuple[str, str, str, str] = ("", "", "", "")
    rows: list[ReportRow] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ReportTable:
    title: str
    header: tuple[str, ...]
    rows: list[tuple[str, ...]]
    widths_mm: tuple[int, ...]


@dataclass(frozen=True)
class ChangeContent:
    """What was changed in a fixed file, and what is left to the student."""

    title: str
    details: list[tuple[str, str]]
    incomplete_title: str | None
    incomplete: list[str]
    tables: list[ReportTable]
    notes: list[str]


def build_report(content: ReportContent) -> bytes:
    return convert_to_pdf(_build_docx(content))


def build_change_report(content: ChangeContent) -> bytes:
    document = _start(content)
    for table in content.tables:
        _subtitle(document, table.title)
        if table.rows:
            _table(document, table)
    return _finish(document, content.notes)


def _build_docx(content: ReportContent) -> bytes:
    document = _start(content)
    _subtitle(document, content.table_title)
    if content.rows:
        rows = [
            (str(number), row.severity, row.message, row.places)
            for number, row in enumerate(content.rows, 1)
        ]
        _table(document, ReportTable("", content.table_header, rows, COLUMN_WIDTHS_MM))
    return _finish(document, content.notes)


def _start(content: ReportContent | ChangeContent):
    document = new_document()
    section = document.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin = section.right_margin = Mm(15)
    section.top_margin = section.bottom_margin = Mm(15)
    style = document.styles["Normal"]
    style.font.name, style.font.size = "Liberation Sans", Pt(10)
    style.paragraph_format.space_after = Pt(4)

    _paragraph(document, content.title, bold=True, size=16)
    for name, value in content.details:
        paragraph = document.add_paragraph()
        paragraph.add_run(f"{name}: ").bold = True
        paragraph.add_run(value)

    if content.incomplete_title:
        heading = _subtitle(document, content.incomplete_title)
        heading.runs[0].font.color.rgb = RGBColor(0xB0, 0x20, 0x20)
        for item in content.incomplete:
            document.add_paragraph(item, style="List Bullet")

    return document


def _finish(document, notes: list[str]) -> bytes:
    for note in notes:
        paragraph = _paragraph(document, note, size=9)
        paragraph.paragraph_format.space_before = Pt(6)

    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _subtitle(document, text: str):
    heading = _paragraph(document, text, bold=True, size=13)
    heading.paragraph_format.space_before = Pt(10)
    heading.paragraph_format.keep_with_next = True
    return heading


def _table(document, content: ReportTable) -> None:
    table = document.add_table(rows=0, cols=len(content.header))
    table.style = "Table Grid"
    table.autofit = False
    # LibreOffice takes widths from the columns, Word from the cells.
    for column, width in zip(table.columns, content.widths_mm, strict=True):
        column.width = Mm(width)
    _row(table, content.header, content.widths_mm, bold=True)
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    table.rows[0]._tr.get_or_add_trPr().append(repeat)
    for row in content.rows:
        _row(table, row, content.widths_mm)


def _row(table, values: tuple[str, ...], widths: tuple[int, ...], bold: bool = False) -> None:
    for cell, value, width in zip(table.add_row().cells, values, widths, strict=True):
        cell.width = Mm(width)
        run = cell.paragraphs[0].add_run(value)
        run.bold, run.font.size = bold, Pt(9)


def _paragraph(document, text: str, bold: bool = False, size: int = 10):
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = paragraph.add_run(text)
    run.bold, run.font.size = bold, Pt(size)
    return paragraph
