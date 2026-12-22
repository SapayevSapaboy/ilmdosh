"""Automatic fixes, and the control that nothing but the formatting changes."""

import io
import re
import shutil
import zipfile

import pytest
from docx import Document as open_document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Mm, Pt

from app.services.reports import TemplateSource, build_changes
from docengine.checker import check_document
from docengine.document import read_document
from docengine.fixes import fix_document
from docengine.fixes.captions import find_references
from docengine.integrity import IntegrityError, Journal, verify
from docengine.package import DocxPackage
from docengine.rendering import locate_pages
from docengine.report import build_change_report
from docengine.structure import analyze
from tests.test_rules import floating_figure, numbered_contents
from tests.thesis import CONTENTS, LONG, Thesis, config, page_break, rewrite

needs_office = pytest.mark.skipif(
    not shutil.which("soffice"), reason="LibreOffice is not installed"
)
MATH = (
    f"<m:oMath {nsdecls('m')}><m:r><m:t>E=m</m:t></m:r>"
    "<m:sSup><m:e><m:r><m:t>c</m:t></m:r></m:e><m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup>"
    "</m:oMath>"
)


def fix(thesis: Thesis, **changes):
    """Fix and require that nothing fixable is left."""
    result = fix_document(thesis.build(), config(**changes))
    assert [(i.message_key, i.params) for i in result.unfixed] == []
    return result


def fixed_keys(result) -> set[str]:
    return {issue.message_key for issue in result.fixed}


def reopen(result):
    return open_document(io.BytesIO(result.data))


def texts(data: bytes) -> list[str]:
    return [b.full_text for b in read_document(DocxPackage(data)).blocks if hasattr(b, "text")]


def part(result, name="word/document.xml") -> str:
    return zipfile.ZipFile(io.BytesIO(result.data)).read(name).decode()


def started(chapter: str = "I BOB. NAZARIY ASOSLAR I") -> Thesis:
    thesis = Thesis()
    thesis.front()
    thesis.chapter(chapter)
    thesis.paragraph_heading("1.1. Tushunchalar 11")
    return thesis


# Formatting through styles


def test_correct_document_is_returned_as_it_is():
    thesis = Thesis()
    thesis.doc.add_paragraph("Titul")
    data = thesis.build()
    result = fix_document(data, config(tables={}, figures={}))
    assert result.data == data and not result.fixed


def test_body_text_is_fixed_by_a_style():
    thesis = started()
    paragraph = thesis.add(LONG)
    paragraph.paragraph_format.line_spacing = Pt(18)
    for text, name in (("qalin", "bold"), ("kursiv", "italic"), ("tag", "underline")):
        run = paragraph.add_run(text)
        setattr(run, name, True)
    paragraph.add_run("2").font.superscript = True
    paragraph.add_run("3").font.subscript = True
    for run in paragraph.runs:
        run.font.size, run.font.name = Pt(12), "Arial"
    result = fix(thesis)
    assert {"text.font", "text.size", "text.alignment", "text.indent"} <= fixed_keys(result)
    assert "text.line_spacing_exact" in fixed_keys(result)

    changed = next(
        p for p in reopen(result).paragraphs if p.text.startswith(LONG[:30]) and "qalin" in p.text
    )
    assert changed.style.name.startswith("Ilmdosh Text")
    assert all(run.font.size is None and run.font.name is None for run in changed.runs)
    _, bold, italic, underline, upper, lower = changed.runs
    assert bold.bold and italic.italic and underline.underline
    assert upper.font.superscript and lower.font.subscript


def test_equal_problems_share_one_style():
    thesis = started()
    for _ in range(5):
        thesis.body().runs[0].font.size = Pt(12)
    result = fix(thesis)
    names = [s.name for s in reopen(result).styles if s.name.startswith("Ilmdosh Text")]
    assert names == ["Ilmdosh Text"]


def test_style_of_the_author_stays_the_base():
    thesis = started()
    style = thesis.doc.styles.add_style("Mening matnim", 1)
    style.font.italic, style.font.size = True, Pt(12)
    thesis.body().style = style
    changed = [p for p in reopen(fix(thesis)).paragraphs if p.style.name.startswith("Ilmdosh Text")]
    assert changed[0].style.base_style.name == "Mening matnim"


def test_character_style_does_not_hide_the_size():
    thesis = started()
    style = thesis.doc.styles.add_style("Atama", 2)
    style.font.italic, style.font.size = True, Pt(11)
    thesis.body().add_run(LONG, style="Atama")
    assert "text.size" in fixed_keys(fix(thesis))


def test_symbols_and_code_keep_their_font():
    thesis = started()
    paragraph = thesis.body()
    paragraph.runs[0].font.name = "Arial"
    paragraph.add_run("a").font.name = "Symbol"
    paragraph.add_run("print()").font.name = "Courier New"
    document = part(fix(thesis))
    assert 'w:ascii="Symbol"' in document and 'w:ascii="Courier New"' in document
    assert 'w:ascii="Arial"' not in document


def test_headings():
    level1 = {"size_pt": 16, "bold": True, "uppercase": True, "new_page": True}
    level1 |= {"space_before_pt": 12, "space_after_pt": 12}
    thesis = Thesis()
    thesis.front()
    thesis.add("I bob. Nazariy asoslar I", align="center", space=3)
    thesis.body()
    result = fix(thesis, headings={"level1": level1})
    assert {
        "heading.size",
        "heading.not_bold",
        "heading.not_uppercase",
        "heading.space_before",
        "heading.new_page",
    } <= fixed_keys(result)
    # Capitals are only shown: the letters of the author stay.
    assert "I bob. Nazariy asoslar I" in texts(result.data)


def test_font_of_headings_and_references():
    font = {"font": "Times New Roman", "size_pt": 14}
    thesis = Thesis()
    thesis.complete()
    for paragraph in thesis.doc.paragraphs:
        if paragraph.text == "KIRISH" or paragraph.text.startswith(("1. Karimov", "1.1.")):
            paragraph.runs[0].font.name, paragraph.runs[0].font.size = "Arial", Pt(12)
    result = fix(thesis, headings={"level1": font, "level2": font}, references=font)
    names = {"heading.font", "heading.size", "reference.font", "reference.size"}
    assert names <= fixed_keys(result)
    assert not names & {issue.message_key for issue in result.after.issues}


def test_bulleted_text_keeps_its_indent():
    thesis = started()
    thesis.add(LONG, align="justify").style = "List Bullet"
    assert "text.indent" not in {i.message_key for i in fix(thesis).before.issues}


def test_footnotes():
    thesis = Thesis()
    thesis.footnote_size = 11
    thesis.complete()
    result = fix(thesis)
    assert "reference.note_size" in fixed_keys(result)
    assert 'w:sz w:val="22"' not in part(result, "word/footnotes.xml")


def test_fixing_twice_changes_nothing_more():
    thesis = started()
    thesis.body().runs[0].font.size = Pt(12)
    thesis.table("Jadval 1")
    first = fix(thesis)
    second = fix_document(first.data, config())
    assert second.data == first.data


# Pages


def test_margins_do_not_touch_a_landscape_page():
    thesis = started()
    thesis.body()
    thesis.doc.sections[-1].left_margin = Mm(20)
    wide = thesis.doc.add_section(WD_SECTION.NEW_PAGE)
    wide.orientation = WD_ORIENT.LANDSCAPE
    wide.page_width, wide.page_height = Mm(297), Mm(210)
    wide.left_margin = Mm(17)
    thesis.table("1.1-jadval")
    last = thesis.doc.add_section(WD_SECTION.NEW_PAGE)
    thesis._setup(last)
    last.orientation = WD_ORIENT.PORTRAIT
    sections = reopen(fix(thesis)).sections
    assert [round(s.left_margin.mm) for s in sections] == [30, 30, 17, 30]
    assert sections[2].orientation == WD_ORIENT.LANDSCAPE


def test_margin_with_a_gutter():
    thesis = started()
    thesis.body()
    for section in thesis.doc.sections:
        section.left_margin, section.gutter = Mm(25), Mm(10)
    result = fix(thesis)
    assert "page.margin" in fixed_keys(result)
    sections = reopen(result).sections
    assert [(round(s.left_margin.mm), round(s.gutter.mm)) for s in sections] == [(30, 0)] * 2


def test_correct_margin_with_a_gutter_is_kept():
    thesis = started()
    thesis.body()
    for section in thesis.doc.sections:
        section.left_margin, section.gutter = Mm(20), Mm(10)
    sections = reopen(fix(thesis)).sections
    assert [(round(s.left_margin.mm), round(s.gutter.mm)) for s in sections] == [(20, 10)] * 2


def test_empty_lines_before_a_chapter_become_a_page_break():
    thesis = started()
    thesis.body()
    for _ in range(12):
        thesis.add()
    thesis.chapter("II BOB. NAZARIY ASOSLAR II", new_page=False)
    thesis.body()
    result = fix(thesis)
    assert "heading.new_page" in fixed_keys(result)
    blocks = read_document(DocxPackage(result.data)).blocks
    chapter = next(b for b in blocks if b.full_text.startswith("II BOB") and not b.in_toc)
    assert chapter.starts_page and blocks[chapter.index - 1].text


def test_chapter_kept_in_place_by_empty_lines_gets_a_real_break():
    thesis = started()
    thesis.body()
    thesis.add()
    chapter = thesis.chapter("II BOB. NAZARIY ASOSLAR II", new_page=False)
    chapter.runs[0]._r.insert(0, OxmlElement("w:lastRenderedPageBreak"))
    thesis.body().runs[0].font.size = Pt(12)
    result = fix(thesis)
    assert "fix.page_break" in fixed_keys(result)
    assert "lastRenderedPageBreak" not in part(result)


def unnumbered(**kwargs) -> Thesis:
    """One section, so the numbers cannot begin at the introduction yet."""
    thesis = Thesis()
    thesis.add("DISSERTATSIYA", bold=True)
    thesis.section("MUNDARIJA")
    for entry in ("KIRISH\t3", "I BOB. NAZARIY ASOSLAR I\t4"):
        thesis.add(entry)
    thesis.section("KIRISH", **kwargs)
    thesis.body()
    thesis.chapter("I BOB. NAZARIY ASOSLAR I")
    thesis.body()
    return thesis


@pytest.mark.parametrize("new_page", [True, False])
def test_page_numbers_begin_at_the_introduction(new_page):
    thesis = unnumbered(new_page=new_page)
    if not new_page:
        page_break(thesis.doc.paragraphs[3])
    result = fix(thesis)
    assert "page.number_missing" in fixed_keys(result)
    document = read_document(DocxPackage(result.data))
    assert [s.number_position for s in document.sections] == [None, "bottom-center"]
    assert document.sections[1].number_start == 3
    introduction = next(b for b in document.blocks if b.full_text == "KIRISH" and b.section == 1)
    assert introduction.starts_page and not introduction.format.page_break_before
    assert 'w:br w:type="page"' not in part(result)


def test_numbers_shown_too_early_and_at_a_wrong_place():
    thesis = unnumbered()
    footer = thesis.doc.sections[0].footer
    footer.paragraphs[0].add_run("Buxoro universiteti")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), " PAGE ")
    thesis.doc.sections[0].header.paragraphs[0]._p.append(field)
    result = fix(thesis)
    assert {"page.number_too_early", "page.number_position"} <= fixed_keys(result)
    front, main = reopen(result).sections
    assert "Buxoro universiteti" in front.footer.paragraphs[0].text
    assert "Buxoro universiteti" in main.footer.paragraphs[0].text
    assert "PAGE" not in front.footer._element.xml + front.header._element.xml
    assert "PAGE" in main.footer._element.xml and "PAGE" not in main.header._element.xml


# Contents


def test_typed_contents_become_a_field():
    result = fix(Thesis().complete())
    assert fixed_keys(result) == {"contents.manual"}
    document = part(result)
    assert r'TOC \o "1-3" \h \z \u' in document
    assert "updateFields" in part(result, "word/settings.xml")
    structure = analyze(read_document(DocxPackage(result.data)), config())
    titles = [(e.level, e.numbers, e.key) for e in structure.contents]
    before = analyze(read_document(DocxPackage(Thesis().complete().build())), config())
    assert titles == [(e.level, e.numbers, e.key) for e in before.contents]
    assert {i.message_key for i in result.remaining} == {"contents.no_page"}


def test_contents_typed_as_a_numbered_list_become_a_field():
    result = fix(numbered_contents(CONTENTS))
    assert fixed_keys(result) == {"contents.manual"}
    assert r'TOC \o "1-3" \h \z \u' in part(result)
    assert "1. KIRISH\t3" not in texts(result.data)


def test_numbered_contents_are_kept_when_the_list_goes_on():
    thesis = numbered_contents(CONTENTS)
    thesis.doc.add_paragraph("Keyingi band", style="List Number")
    result = fix_document(thesis.build(), config())
    assert "contents.manual" in {i.message_key for i in result.unfixed}
    assert "1. KIRISH\t3" in texts(result.data)


def test_caption_in_a_text_box_is_not_changed():
    thesis = floating_figure("1.4-rasm. Tuzilma")
    for section in thesis.doc.sections:
        section.left_margin = Mm(25)
    result = fix_document(thesis.build(), config())
    assert "page.margin" in fixed_keys(result)
    assert "figure.number" in {i.message_key for i in result.after.issues}
    assert "1.4-rasm. Tuzilma" in part(result)


def test_contents_list_only_what_is_written_and_the_report_says_so():
    thesis = started()
    thesis.body()
    result = fix(thesis)
    assert "contents.not_in_text" in {i.message_key for i in result.incomplete}


def test_missing_chapter_summary_is_still_reported():
    thesis = Thesis()
    thesis.front(entries=["KIRISH\t3", "I BOB. ASOSLAR\t4", "I bob bo‘yicha xulosa\t9"])
    thesis.chapter("I BOB. ASOSLAR")
    thesis.body()
    result = fix(thesis)
    assert "contents.summary_not_in_text" in {i.message_key for i in result.remaining}


def test_contents_typed_in_a_table_and_with_breaks():
    thesis = Thesis()
    thesis.section("MUNDARIJA")
    table = thesis.doc.add_table(rows=3, cols=2)
    lines = (("KIRISH", "3"), ("I BOB. NAZARIY ASOSLAR I", "4"), ("1.1. Tushunchalar 11", "4"))
    for row, line in zip(table.rows, lines, strict=True):
        for cell, value in zip(row.cells, line, strict=True):
            cell.text = value
    thesis.number_pages()
    thesis.section("KIRISH", new_page=False)
    thesis.body()
    thesis.chapter("I BOB. NAZARIY ASOSLAR I")
    thesis.paragraph_heading("1.1. Tushunchalar 11")
    thesis.body()
    result = fix(thesis)
    assert "contents.manual" in fixed_keys(result)
    assert not reopen(result).tables and len(reopen(result).sections) == 2


def test_text_after_the_contents_is_not_deleted():
    thesis = Thesis()
    thesis.section("MUNDARIJA")
    thesis.add("KIRISH")
    thesis.add("I BOB. NAZARIY ASOSLAR I")
    thesis.add("Muallifning qisqa izohi")
    thesis.section("KIRISH")
    thesis.body()
    thesis.chapter("I BOB. NAZARIY ASOSLAR I")
    thesis.body()
    assert "Muallifning qisqa izohi" in texts(fix(thesis).data)


def test_every_old_line_is_kept_or_reported():
    thesis = Thesis()
    thesis.front(entries=["KIRISH\t3", "ATAMALAR\t4", "I BOB. ASOSLAR\t5", "YO‘Q BO‘LIM\t9"])
    thesis.section("Atamalar")
    thesis.body()
    thesis.chapter("I BOB. ASOSLAR")
    thesis.body()
    result = fix(thesis)
    structure = analyze(read_document(DocxPackage(result.data)), config())
    assert [e.title for e in structure.contents] == ["KIRISH", "Atamalar", "ASOSLAR"]
    lost = [i for i in result.remaining if i.message_key == "fix.contents_line"]
    assert [p.excerpt for i in lost for p in i.locations] == ["YO‘Q BO‘LIM 9"]


def test_title_on_two_lines():
    thesis = Thesis()
    thesis.front(entries=["KIRISH\t3", "I BOB. NAZARIY ASOSLAR\t4"])
    thesis.chapter("I BOB")
    thesis.chapter("NAZARIY ASOSLAR", new_page=False)
    thesis.body()
    result = fix(thesis)
    structure = analyze(read_document(DocxPackage(result.data)), config())
    assert len(structure.main_chapters) == 1
    assert "contents.title_mismatch" not in {i.message_key for i in result.after.issues}


# Numbers of tables and figures


def test_numbers_and_mentions():
    thesis = started()
    thesis.body("Natijalar 1-jadvalda, 1-rasmda va (2-jadval) keltirilgan. " + LONG)
    thesis.table("1-jadval")
    thesis.figure("1-rasm. Tuzilma")
    thesis.table("2-jadval")
    thesis.chapter("II BOB. NAZARIY ASOSLAR II")
    thesis.body("2, 3-jadvallar va 1-rasm taqqoslandi; 5 jadval, [4, 3-jadval]. " + LONG)
    thesis.table("3-jadval")
    result = fix(thesis)
    lines = texts(result.data)
    assert any("1.1-jadvalda, 1.1-rasmda va (1.2-jadval)" in line for line in lines)
    assert any("1.2, 2.1-jadvallar va 1.1-rasm" in line for line in lines)
    assert any("5 jadval, [4, 3-jadval]" in line for line in lines)
    assert {"1.1-jadval", "1.2-jadval", "2.1-jadval", "1.1-rasm. Tuzilma"} <= set(lines)
    assert "SEQ Jadval_1" in part(result) and "SEQ Jadval_2" in part(result)
    changes = {(n.kind, n.old, n.new, n.is_reference) for n in result.numbers}
    assert ("table", "3", "2.1", False) in changes and ("table", "3", "2.1", True) in changes


def test_mention_of_a_number_used_twice():
    thesis = started()
    thesis.body("Bu 1-jadvalda. " + LONG)
    thesis.table("1-jadval")
    thesis.chapter("II BOB. NAZARIY ASOSLAR II")
    thesis.body("Bu esa 1-jadvalda. " + LONG)
    thesis.table("1-jadval")
    thesis.chapter("III BOB. NAZARIY ASOSLAR III")
    thesis.body("Qaysi 1-jadval? " + LONG)
    result = fix(thesis)
    lines = texts(result.data)
    assert any("Bu 1.1-jadvalda" in line for line in lines)
    assert any("Bu esa 2.1-jadvalda" in line for line in lines)
    assert any("Qaysi 1-jadval?" in line for line in lines)
    assert [n.old for n in result.numbers if n.new is None] == ["1"]


def test_word_first_split_runs_and_old_fields():
    thesis = started()
    caption = thesis.add("Jad", align="right")
    caption.add_run("val ").bold = True
    field = parse_xml(
        f'<w:fldSimple {nsdecls("w")} w:instr=" SEQ Jadval \\* ARABIC ">'
        "<w:r><w:t>7</w:t></w:r></w:fldSimple>"
    )
    caption._p.append(field)
    caption.add_run(". Aholi soni")
    thesis.table(caption=None)
    result = fix(thesis)
    assert "1.1-jadval. Aholi soni" in texts(result.data)
    assert part(result).count("SEQ") == 1


def test_continued_table_keeps_the_number():
    thesis = started()
    thesis.table("1-jadval")
    thesis.table("1-jadval davomi")
    thesis.table("2-jadval")
    lines = texts(fix(thesis).data)
    assert {"1.1-jadval", "1.1-jadval davomi", "1.2-jadval"} <= set(lines)


def test_caption_in_another_language_keeps_its_word():
    thesis = started()
    thesis.table("Таблица 1")
    result = fix(thesis)
    assert "Таблица 1.1" in texts(result.data)
    assert "table.label" in {i.message_key for i in result.remaining}


def test_number_made_by_a_list_is_left_to_the_student():
    thesis = started()
    thesis.add("jadval", align="right").style = "List Number"
    thesis.table(caption=None)
    result = fix(thesis)
    assert not result.numbers


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("2.1-jadvalda", ["2.1"]),
        ("2.1 jadvaldan", ["2.1"]),
        ("1 va 2-jadvallarda", ["1", "2"]),
        ("3- va 4-jadvalda", ["3", "4"]),
        ("2025-yil 12, 3-jadvalda", ["3"]),
        ("12 jadval tuzildi", []),
        ("[12, 3-jadval]", []),
        ("в таблице 5 и табл. 6", ["5", "6"]),
        ("5-жадвалда", ["5"]),
        ("3-jadvalchi", []),
    ],
)
def test_find_table_references(text, numbers):
    assert [text[a:b] for a, b in find_references(text, "table")] == numbers


def test_official_document_is_not_a_figure():
    assert find_references("2-rasmiy hujjat va 2-расмий", "figure") == []
    assert len(find_references("2-rasmda, 3-rasmlar, рис. 4", "figure")) == 3


# Content that must survive


def rich() -> Thesis:
    """Formulas, pictures, notes, merged cells, a wide page, languages and typed contents."""
    thesis = started()
    formula = thesis.add("Formula: ")
    formula._p.append(parse_xml(MATH))
    formula.add_run(" (1.1)")
    thesis.body("Аралаш matn English text и русский текст. " + LONG, note="Karimov A. 2015.")
    table = thesis.table("1-jadval")
    table.cell(0, 0).merge(table.cell(1, 1))
    thesis.figure("1-rasm. Tuzilma")
    for paragraph in thesis.doc.paragraphs[-4:]:
        for run in paragraph.runs:
            run.font.size = Pt(12)
    wide = thesis.doc.add_section(WD_SECTION.NEW_PAGE)
    wide._sectPr.remove(wide._sectPr.find(qn("w:pgNumType")))  # The numbers go on.
    wide.orientation = WD_ORIENT.LANDSCAPE
    wide.page_width, wide.page_height = Mm(297), Mm(210)
    thesis.table("2-jadval")
    last = thesis.doc.add_section(WD_SECTION.NEW_PAGE)
    last.orientation = WD_ORIENT.PORTRAIT
    thesis._setup(last)
    thesis.back()
    return thesis


def test_rich_document():
    result = fix(rich())
    document = part(result)
    assert "<m:sSup>" in document and "w:vMerge" in document and "w:gridSpan" in document
    assert document.count("<pic:pic") == 1 and "footnoteReference" in document
    assert {"contents.manual", "table.numbering", "text.size"} <= fixed_keys(result)


def damage(name: str, old: str, new: str):
    def change(content: bytes) -> bytes:
        changed = re.sub(old, new, content.decode(), count=1)
        assert changed != content.decode()
        return changed.encode()

    return {name: change}


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (damage("word/document.xml", "natijalar tahlil", "natija tahlil"), "text"),
        (damage("word/document.xml", "<m:t>2</m:t>", "<m:t>3</m:t>"), "formula"),
        (damage("word/document.xml", "<w:drawing>.*?</w:drawing>", ""), "image"),
        (damage("word/document.xml", "<w:t>12</w:t>", "<w:t>13</w:t>"), "table"),
        (damage("word/document.xml", '<w:gridSpan w:val="2"/>', ""), "table"),
        (damage("word/document.xml", "<w:b/>", ""), "format"),
        (damage("word/footnotes.xml", "Karimov", "Karim"), "note"),
        (damage("word/document.xml", "<w:p>(?:(?!</w:p>).)*Asosiy ko.*?</w:p>", ""), "text"),
        (damage("word/styles.xml", 'w:val="28"', 'w:val="24"'), "style"),
        ({"word/media/image1.png": b"other"}, "part"),
        ({"word/new.xml": b"<a/>"}, "part"),
    ],
)
def test_control_notices_every_change(change, code):
    data = rich().build()
    with pytest.raises(IntegrityError) as error:
        verify(DocxPackage(data), DocxPackage(rewrite(data, change)), Journal())
    assert error.value.code == code


def test_control_rejects_a_change_missing_from_the_journal(monkeypatch):
    monkeypatch.setattr(Journal, "replace", lambda *args: None)
    with pytest.raises(IntegrityError):
        fix_document(rich().build(), config())


def test_control_rejects_a_fix_that_loses_text(monkeypatch):
    from docengine.fixes.editor import Editor

    build = Editor.build

    def broken(self):
        self.document.findall(".//" + qn("w:t"))[-1].text = "boshqa"
        return build(self)

    monkeypatch.setattr(Editor, "build", broken)
    with pytest.raises(IntegrityError):
        fix_document(rich().build(), config())


# Report and pages


@pytest.mark.parametrize("lang", ["uz", "ru"])
def test_report_of_changes(lang):
    result = fix(rich())
    source = TemplateSource("Test universiteti", "Nizom", None, approved=False)
    content = build_changes(result, source, lang)
    assert content.incomplete_title and len(content.tables) == 3
    report = open_document(io.BytesIO(build_change_report(content)))
    rows = [[cell.text for cell in row.cells] for table in report.tables for row in table.rows]
    assert any("1.2" in row for row in rows)
    assert not any("{" in cell for row in rows for cell in row)


@needs_office
def test_contents_get_page_numbers():
    result = fix_document(rich().build(), config(), locate_pages)
    assert not result.unfixed
    structure = analyze(read_document(DocxPackage(result.data)), config())
    pages = [entry.page for entry in structure.contents]
    assert pages[0] == 3 and pages == sorted(pages)
    assert "contents.no_page" not in {i.message_key for i in result.after.issues}
    again = check_document(result.data, config(), locate_pages)
    assert not [i for i in again.issues if i.auto_fixable]
