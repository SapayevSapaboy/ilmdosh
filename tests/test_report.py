"""Texts of the report, and the parts that need LibreOffice."""

import io
import re
import shutil
from datetime import date
from pathlib import Path
from string import Formatter

import pytest
from docx import Document as open_document
from pypdf import PdfReader

from app.i18n import load_locale
from app.services.reports import TemplateSource, build_content, describe
from docengine.checker import check_document
from docengine.issues import Issue, Severity
from docengine.package import DocxPackage
from docengine.rendering import _bookmarked_copy, locate_pages
from docengine.report import COLUMN_WIDTHS_MM, _build_docx, build_report
from tests.thesis import Thesis, config, rewrite

ROOT = Path(__file__).resolve().parent.parent
SOURCE = TemplateSource("Test universiteti", "Nizom", date(2025, 3, 1), approved=True)
needs_office = pytest.mark.skipif(
    not shutil.which("soffice"), reason="LibreOffice is not installed"
)


def unfinished() -> Thesis:
    thesis = Thesis()
    thesis.front()
    thesis.chapters(1)
    return thesis


def fields(text: str) -> set[str]:
    return {name for _, name, _, _ in Formatter().parse(text) if name}


def test_every_message_is_translated():
    sources = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "docengine").rglob("*.py"))
    kinds = "fix|section|heading|contents|volume|page|text|table|figure|reference"
    used = set(re.findall(rf'"((?:{kinds})\.[a-z_]+)"', sources))
    used |= {
        f"{kind}.{name}"
        for kind in ("table", "figure")
        for name in re.findall(r'\{self\.kind\}\.([a-z_]+)"', sources)
    }
    used |= {f"error.{code}" for code in re.findall(r'DocumentError\(\s*"([a-z_]+)"', sources)}
    assert len(used) > 60
    for lang in ("uz", "ru"):
        assert used <= load_locale(lang).keys()


def test_translations_use_the_same_fields():
    uz, ru = load_locale("uz"), load_locale("ru")
    for key, text in uz.items():
        assert fields(text) >= fields(ru[key]) - {"level"}, key


def test_issue_is_described_in_both_languages():
    issue = Issue(
        type="page",
        severity=Severity.ERROR,
        message_key="page.margin",
        params={"side": "left", "expected": 30, "actual": 20},
        auto_fixable=True,
        count=2,
        locations=[],
    )
    assert describe(issue, "uz") == "Chap hoshiya 20 mm, kerak: 30 mm (2 ta joyda)"
    assert describe(issue, "ru") == "Левое поле 20 мм, нужно: 30 мм (мест: 2)"


@pytest.mark.parametrize("lang", ["uz", "ru"])
def test_unfinished_work_comes_first_in_the_report(lang):
    result = check_document(unfinished().build(), config())
    content = build_content(result, SOURCE, lang)
    assert content.incomplete_title
    assert len(content.incomplete) == len(result.incomplete) > 3
    assert ("01.03.2025") in dict(content.details).values()
    assert all(row.message and "{" not in row.message for row in content.rows)

    complete = check_document(Thesis().complete().build(), config())
    assert build_content(complete, SOURCE, lang).incomplete_title is None


def test_external_links_are_removed_before_rendering():
    link = (
        b'<Relationship Id="rIdX" TargetMode="External" Target="http://evil.example/a.png" '
        b'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"/>'
    )
    data = rewrite(
        Thesis().complete().build(),
        {
            "word/_rels/document.xml.rels": lambda old: old.replace(
                b"</Relationships>", link + b"</Relationships>"
            )
        },
    )
    copy = DocxPackage(_bookmarked_copy(DocxPackage(data)))
    assert b"evil.example" not in copy.read("word/_rels/document.xml.rels")


def test_report_columns_have_their_widths():
    content = build_content(check_document(unfinished().build(), config()), SOURCE, "uz")
    table = open_document(io.BytesIO(_build_docx(content))).tables[0]
    assert tuple(round(column.width.mm) for column in table.columns) == COLUMN_WIDTHS_MM


@needs_office
def test_pages_are_found():
    thesis = Thesis().complete()
    data = thesis.build()
    pages = locate_pages(DocxPackage(data))
    texts = [p.text for p in thesis.doc.paragraphs]
    introduction = texts.index("KIRISH")
    assert pages.pages[0] == 1
    assert pages.pages[texts.index("MUNDARIJA")] == 2
    assert pages.pages[introduction] == 3
    assert pages.total == 8
    result = check_document(data, config(), locate_pages)
    assert {i.message_key for i in result.issues} == {"contents.manual", "volume.pages"}


@needs_office
def test_pdf_report():
    result = check_document(unfinished().build(), config(), locate_pages)
    pdf = PdfReader(io.BytesIO(build_report(build_content(result, SOURCE, "uz"))))
    text = " ".join(page.extract_text() for page in pdf.pages)
    for expected in ("Test universiteti", "Nizom", "01.03.2025", "Ish to'liq emas"):
        assert expected in text
