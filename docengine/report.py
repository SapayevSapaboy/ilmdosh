"""Lays out a report as PDF. All texts come translated from the caller."""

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


def build_report(content: ReportContent) -> bytes:
    return convert_to_pdf(_build_docx(content))


def _build_docx(content: ReportContent) -> bytes:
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
        heading = _paragraph(document, content.incomplete_title, bold=True, size=13)
        heading.paragraph_format.space_before = Pt(10)
        heading.runs[0].font.color.rgb = RGBColor(0xB0, 0x20, 0x20)
        for item in content.incomplete:
            document.add_paragraph(item, style="List Bullet")

    heading = _paragraph(document, content.table_title, bold=True, size=13)
    heading.paragraph_format.space_before = Pt(10)
    if content.rows:
        _table(document, content)
    for note in content.notes:
        paragraph = _paragraph(document, note, size=9)
        paragraph.paragraph_format.space_before = Pt(6)

    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _table(document, content: ReportContent) -> None:
    table = document.add_table(rows=0, cols=4)
    table.style = "Table Grid"
    table.autofit = False
    # LibreOffice takes widths from the columns, Word from the cells.
    for column, width in zip(table.columns, COLUMN_WIDTHS_MM, strict=True):
        column.width = Mm(width)
    _row(table, content.table_header, bold=True)
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    table.rows[0]._tr.get_or_add_trPr().append(repeat)
    for number, row in enumerate(content.rows, 1):
        _row(table, (str(number), row.severity, row.message, row.places))


def _row(table, values: tuple[str, ...], bold: bool = False) -> None:
    for cell, value, width in zip(table.add_row().cells, values, COLUMN_WIDTHS_MM, strict=True):
        cell.width = Mm(width)
        run = cell.paragraphs[0].add_run(value)
        run.bold, run.font.size = bold, Pt(9)


def _paragraph(document, text: str, bold: bool = False, size: int = 10):
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = paragraph.add_run(text)
    run.bold, run.font.size = bold, Pt(size)
    return paragraph
