"""Ordinary habits of authors that must not be taken for mistakes, or make the file worse."""

import io
import zipfile

import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.shared import Pt

from docengine.checker import check_document
from docengine.fixes import fix_document
from docengine.rules import PageMap
from docengine.structure import parse_heading
from docengine.template import unchecked
from tests.thesis import CONTENTS, LONG, Thesis, config

CHAPTERS = [f"{roman} BOB. NAZARIY ASOSLAR {roman}" for roman in ("I", "II", "III")]
NS = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:v="urn:schemas-microsoft-com:vml" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)


def write(chapters=CHAPTERS, paragraph=None, third=None, intro=()) -> Thesis:
    """A complete thesis; "third" writes at the end of every paragraph of the third chapter."""
    thesis = Thesis()
    thesis.front()
    for line in intro:
        thesis.add(line)
    for number, title in enumerate(chapters, 1):
        thesis.chapter(title)
        for index in (1, 2):
            (paragraph or thesis.paragraph_heading.__func__)(
                thesis, f"{number}.{index}. Tushunchalar {number}{index}"
            )
            thesis.body(note="Karimov A. Iqtisodiy islohotlar nazariyasi. – T.: Fan, 2015.")
            if third and number == 3:
                third(thesis, f"3.{index}")
    thesis.back()
    return thesis


def keys(data: bytes, **changes) -> list[str]:
    ignored = {"contents.manual", "reference.unused"}
    found = check_document(data, config(**changes)).issues
    return [issue.message_key for issue in found if issue.message_key not in ignored]


def lines(data: bytes, word: str) -> list[str]:
    return [p.text for p in Document(io.BytesIO(data)).paragraphs if word in p.text]


# Captions


def table_then_sentence(thesis, number):
    thesis.table(f"{number}-jadval")
    last = thesis.doc.paragraphs[-1]._p
    last.getparent().remove(last)
    thesis.body(f"{number}-jadval ma'lumotlari shuni ko'rsatadiki, o'sish kuzatilgan.")
    thesis.body()


def sentence_then_figure(thesis, number):
    thesis.body(f"{number}-rasm asosida xulosa qilish mumkinki, tuzilma murakkab.")
    thesis.figure(f"{number}-rasm. Tuzilma")


def capital_sentence_after_figure(thesis, number):
    thesis.figure(f"{number}-rasm. Tuzilma")
    last = thesis.doc.paragraphs[-1]._p
    last.getparent().remove(last)
    thesis.body(f"{number}-rasm Buxoro viloyatidagi o'sishni ko'rsatadi.")


@pytest.mark.parametrize(
    ("third", "word"),
    [
        (table_then_sentence, "jadval"),
        (sentence_then_figure, "rasm"),
        (capital_sentence_after_figure, "rasm"),
    ],
)
def test_sentence_about_a_table_or_figure_is_not_its_caption(third, word):
    thesis = write(third=third)
    # Something to fix, so that the whole fixer runs.
    thesis.doc.styles["Normal"].paragraph_format.line_spacing = 1
    data = thesis.build()
    assert set(keys(data)) == {"text.line_spacing"}
    assert lines(fix_document(data, config()).data, word) == lines(data, word)


def test_small_letter_caption_is_still_a_caption():
    def third(thesis, number):
        thesis.figure(f"{number}-rasm. tuzilma")
        thesis.figure(f"{number[:-1]}{int(number[-1]) + 2}-rasm iqtisodiy model")

    found = keys(write(third=third).build())
    assert "figure.no_caption" not in found


# Chapters


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("IKKINCHI BOB. TAHLIL", 2),
        ("Учинчи боб. Таҳлил", 3),
        ("ГЛАВА ВТОРАЯ. АНАЛИЗ", 2),
        ("П БОБ. ТАҲЛИЛ", 2),
        ("Ш БОБ. ТАКЛИФЛАР", 3),
        ("ll BOB. TAHLIL", 2),
        ("Ⅱ BOB. TAHLIL", 2),
        ("II ВОВ. TAHLIL", 2),
        ("I BOB. ASOSLAR", 1),
    ],
)
def test_chapter_numbers_typed_in_other_ways(text, number):
    heading = parse_heading(text)
    assert heading and (heading.level, heading.numbers) == (1, (number,))


@pytest.mark.parametrize("text", ["Birinchi bobda nazariya yoritilgan", "Uchinchidan, narx"])
def test_ordinary_words_are_not_chapters(text):
    assert parse_heading(text) is None


@pytest.mark.parametrize("second", ["IKKINCHI BOB. TAHLIL", "TAHLILIY QISM"])
def test_numbers_of_tables_survive_an_unusual_chapter_heading(second):
    def tables(thesis, number):
        thesis.table(f"{number}-jadval")

    thesis = write([CHAPTERS[0], second, CHAPTERS[2]], third=tables)
    position = next(p for p in thesis.doc.paragraphs if p.text == "2.2. Tushunchalar 22")
    table = thesis.doc.tables[0]._tbl
    caption = parse_xml(
        f'<w:p {NS}><w:pPr><w:jc w:val="right"/></w:pPr><w:r><w:t>2.1-jadval</w:t></w:r></w:p>'
    )
    copy = parse_xml(table.xml)
    position._p.addnext(caption)
    caption.addnext(copy)
    thesis.doc.styles["Normal"].paragraph_format.line_spacing = 1
    data = thesis.build()
    assert "table.number" not in keys(data)
    assert lines(fix_document(data, config()).data, "jadval") == lines(data, "jadval")


def test_plain_heading_is_recognised_by_the_contents():
    data = write(paragraph=lambda thesis, text: thesis.add(text, space=12)).build()
    assert keys(data) == []
    fixed = fix_document(data, config())
    assert fixed.lost_lines == []
    assert len(lines(fixed.data, "Tushunchalar")) == 12  # Six lines of contents, six headings.


def test_chapters_listed_in_the_introduction_are_not_headings():
    thesis = write(intro=[f"{title.capitalize()}" for title in CHAPTERS])
    data = thesis.build()
    assert keys(data) == []
    fixed = Document(io.BytesIO(fix_document(data, config()).data))
    listed = [p for p in fixed.paragraphs if p.text in {t.capitalize() for t in CHAPTERS}]
    assert len(listed) == 3
    assert not any(p.style.name.startswith("Ilmdosh Heading") for p in listed)


def test_space_around_a_title_typed_on_two_lines():
    thesis = write()
    for paragraph in list(thesis.doc.paragraphs):
        if paragraph.text in CHAPTERS:
            number, title = paragraph.text.split(". ")
            paragraph.runs[0].text = number
            paragraph.paragraph_format.space_after = Pt(0)
            second = thesis.add(title, bold=True, align="center")
            second.paragraph_format.space_after = Pt(12)
            paragraph._p.addnext(second._p)
    assert keys(thesis.build()) == []


# Contents


@pytest.mark.parametrize("title", ["REJA", "Оглавление"])
def test_contents_with_another_title(title):
    thesis = write()
    next(p for p in thesis.doc.paragraphs if p.text == "MUNDARIJA").runs[0].text = title
    found = keys(thesis.build())
    assert "section.missing" not in found and "heading.sequence" not in found
    assert "section.name" in found


def test_word_updates_automatic_contents_after_the_fix():
    thesis = write()
    title = next(p for p in thesis.doc.paragraphs if p.text == "MUNDARIJA")
    rows = [p for p in thesis.doc.paragraphs if "\t" in p.text]
    assert len(rows) == len(CONTENTS)
    begin = f'<w:r {NS}><w:fldChar w:fldCharType="begin"/></w:r>'
    code = f'<w:r {NS}><w:instrText>TOC \\o "1-3"</w:instrText></w:r>'
    middle = f'<w:r {NS}><w:fldChar w:fldCharType="separate"/></w:r>'
    for xml in (begin, code, middle):
        rows[0].runs[0]._r.addprevious(parse_xml(xml))
    rows[-1]._p.append(parse_xml(f'<w:r {NS}><w:fldChar w:fldCharType="end"/></w:r>'))
    assert title.text
    thesis.doc.styles["Normal"].paragraph_format.line_spacing = 1
    data = thesis.build()

    def pages(package):
        # Everything is on page 40, so every number in the contents is old.
        return PageMap(dict.fromkeys(range(500), 40), 40)

    fixed = fix_document(data, config(), pages)
    settings = zipfile.ZipFile(io.BytesIO(fixed.data)).read("word/settings.xml")
    assert b"updateFields" in settings
    assert "contents.page_mismatch" not in {i.message_key for i in fixed.after.issues}


# Formulas, fonts, other files


def test_mathtype_formula_is_not_a_picture():
    thesis = write()
    paragraph = thesis.body("Formula quyidagicha hisoblanadi va natija jadvalda keltiriladi. " * 2)
    paragraph._p.append(
        parse_xml(
            f'<w:r {NS}><w:object><v:shape><v:imagedata r:id="rId1"/></v:shape>'
            '<o:OLEObject Type="Embed" ProgID="Equation.DSMT4" r:id="rId1"/></w:object></w:r>'
        )
    )
    chapter = next(p for p in thesis.doc.paragraphs if p.text == CHAPTERS[2])
    chapter._p.addprevious(paragraph._p)
    paragraph.runs[0].font.name = "Arial"
    assert keys(thesis.build()) == ["text.font"]


def test_font_that_the_requirement_does_not_name_is_only_a_hint():
    thesis = write()
    for paragraph in thesis.doc.paragraphs:
        if paragraph.text in (CHAPTERS[0], "KIRISH") or paragraph.text.startswith("1. Karimov"):
            paragraph.runs[0].font.name = "Comic Sans MS"
    issues = check_document(thesis.build(), config()).issues
    hints = {i.message_key: i for i in issues if ".other_" in i.message_key}
    assert set(hints) == {"heading.other_font", "reference.other_font"}
    assert hints["heading.other_font"].count == 2
    assert all(i.severity == "uncertain" and not i.auto_fixable for i in hints.values())


@pytest.mark.parametrize(
    "texts",
    [["Salom"], ["IJARA SHARTNOMASI", *(f"{n}. Tomonlar. {LONG}" for n in range(1, 9))]],
)
def test_other_files_do_not_look_like_a_thesis(texts):
    document, output = Document(), io.BytesIO()
    for text in texts:
        document.add_paragraph(text)
    document.save(output)
    assert not check_document(output.getvalue(), config()).looks_like_thesis


def test_unfinished_thesis_looks_like_a_thesis():
    thesis = Thesis()
    thesis.chapter(CHAPTERS[0])
    thesis.body()
    assert check_document(thesis.build(), config()).looks_like_thesis
    assert check_document(write().build(), config()).looks_like_thesis


def test_what_is_not_checked_is_named():
    full = config()
    assert "indent" not in unchecked(full) and "title_page" in unchecked(full)
    assert "indent" in unchecked(config(body={"font": "Times New Roman"}))
    assert "reference_groups" in unchecked(config(references={"order": "grouped"}))
