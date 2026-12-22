"""Every rule on a correct and on a broken document."""

import io

import pytest
from docx.enum.section import WD_ORIENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt

from docengine.checker import check_document
from docengine.document import read_document
from docengine.package import DocxPackage
from docengine.rules import PageMap
from docengine.rules.references import cited_numbers, same_source
from docengine.structure import analyze, close_letters
from tests.thesis import CONTENTS, LONG, PNG, SOURCES, Thesis, config, text_box


def check(thesis: Thesis, pages=None, **changes):
    locate = (lambda package: pages) if pages else None
    return check_document(thesis.build(), config(**changes), locate)


def keys(thesis: Thesis, **kwargs) -> set[str]:
    return {issue.message_key for issue in check(thesis, **kwargs).issues}


def find(thesis: Thesis, key: str, **kwargs):
    found = [issue for issue in check(thesis, **kwargs).issues if issue.message_key == key]
    assert found, key
    return found[0]


def with_chapters(write) -> Thesis:
    """A complete thesis with extra content at the end of the first chapter."""
    thesis = Thesis()
    thesis.front()
    thesis.chapter("I BOB. NAZARIY ASOSLAR I")
    for index in (1, 2):
        thesis.paragraph_heading(f"1.{index}. Tushunchalar 1{index}")
        thesis.body(note=SOURCES[index - 1])
    write(thesis)
    for number, roman in ((2, "II"), (3, "III")):
        thesis.chapter(f"{roman} BOB. NAZARIY ASOSLAR {roman}")
        for index in (1, 2):
            thesis.paragraph_heading(f"{number}.{index}. Tushunchalar {number}{index}")
            thesis.body()
    thesis.back()
    return thesis


def test_correct_document_has_no_problems():
    def content(thesis):
        thesis.table("1.1-jadval")
        thesis.table("1.2-jadval")
        thesis.figure("1.1-rasm. Tuzilma")

    result = check(with_chapters(content))
    assert {issue.message_key for issue in result.issues} == {"contents.manual"}
    assert result.incomplete == []


# PageRule


def test_margins_and_size():
    thesis = Thesis().complete()
    for section in thesis.doc.sections:
        section.left_margin, section.page_height = Mm(20), Mm(279)
    issue = find(thesis, "page.margin")
    assert issue.params == {"side": "left", "expected": 30, "actual": 20}
    assert issue.auto_fixable
    assert "page.size" in keys(thesis)


def test_landscape_page_keeps_its_own_margins():
    thesis = Thesis().complete()
    section = thesis.doc.add_section()
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = Mm(297), Mm(210)
    section.left_margin = Mm(20)
    assert not {"page.margin", "page.size"} & keys(thesis)


def test_gutter_is_a_part_of_the_margin():
    thesis = Thesis().complete()
    for section in thesis.doc.sections:
        section.left_margin, section.gutter = Mm(20), Mm(10)
    assert "page.margin" not in keys(thesis)

    for section in thesis.doc.sections:
        section.left_margin = Mm(25)
    issue = find(thesis, "page.margin")
    assert issue.params == {"side": "left", "expected": 30, "actual": 35}


def test_gutter_at_the_top_of_the_page():
    thesis = Thesis().complete()
    thesis.doc.settings.element.append(OxmlElement("w:gutterAtTop"))
    for section in thesis.doc.sections:
        section.gutter = Mm(10)
    issue = find(thesis, "page.margin")
    assert issue.params == {"side": "top", "expected": 20, "actual": 30}


def test_page_number_is_missing():
    thesis = Thesis()
    thesis.section("KIRISH")
    thesis.body()
    assert "page.number_missing" in keys(thesis)


def test_page_number_position():
    thesis = Thesis()
    thesis.add("DISSERTATSIYA")
    thesis.number_pages(align="right")
    thesis.section("KIRISH", new_page=False)
    thesis.body()
    issue = find(thesis, "page.number_position")
    assert issue.params == {"expected": "bottom-center", "actual": "bottom-right"}


def test_page_number_shown_too_early():
    thesis = Thesis()
    thesis.number_pages(start=1)
    thesis.add("DISSERTATSIYA")
    thesis.section("MUNDARIJA")
    thesis.add("KIRISH\t3")
    thesis.section("KIRISH")
    thesis.body()
    assert "page.number_too_early" in keys(thesis)
    assert "page.number_too_early" not in keys(Thesis().complete())


def test_first_page_number():
    thesis = Thesis()
    thesis.add("DISSERTATSIYA")
    thesis.number_pages(start=5)
    thesis.section("KIRISH", new_page=False)
    thesis.body()
    count = len(thesis.doc.paragraphs)
    pages = PageMap({index: 1 if index < 2 else 2 for index in range(count)}, 2)
    assert find(thesis, "page.number_start", pages=pages).params["actual"] == 5


# BodyTextRule


def test_body_text_problems_are_grouped():
    thesis = Thesis().complete()
    for paragraph in thesis.doc.paragraphs:
        if paragraph.text.startswith(LONG[:20]):
            paragraph.paragraph_format.line_spacing = 1.0
            paragraph.paragraph_format.first_line_indent = Mm(0)
            paragraph.alignment = 0
            paragraph.runs[0].font.size = Pt(12)
            paragraph.runs[0].font.name = "Arial"
    for key, expected, actual in (
        ("text.line_spacing", 1.5, 1),
        ("text.indent", 12.5, 0),
        ("text.alignment", "justify", "left"),
        ("text.size", 14, 12),
        ("text.font", "Times New Roman", "Arial"),
    ):
        issue = find(thesis, key)
        assert issue.params == {"expected": expected, "actual": actual}
        assert issue.count == 8
        assert issue.locations[0].section == "introduction"
        assert issue.locations[1].heading == "1.1"


def test_fixed_line_spacing():
    thesis = Thesis().complete()
    thesis.body().paragraph_format.line_spacing = Pt(18)
    assert "text.line_spacing_exact" not in keys(thesis)  # The list of references.

    def content(thesis):
        thesis.body().paragraph_format.line_spacing = Pt(18)

    assert find(with_chapters(content), "text.line_spacing_exact").params["actual"] == 18


def test_other_places_do_not_follow_body_text():
    def content(thesis):
        thesis.table("1.1-jadval").rows[0].cells[0].paragraphs[0].runs[0].font.size = Pt(10)
        code = thesis.add("for x in range(10): print(x)")
        code.runs[0].font.name, code.runs[0].font.size = "Courier New", Pt(10)
        thesis.add("Manba: muallif ishlanmasi").runs[0].font.size = Pt(11)

    thesis = with_chapters(content)
    thesis.doc.paragraphs[0].runs[0].font.size = Pt(20)
    assert not {"text.size", "text.font"} & keys(thesis)


def test_empty_template_checks_nothing_about_text():
    thesis = Thesis().complete()
    thesis.doc.styles["Normal"].font.size = Pt(8)
    assert "text.size" not in keys(thesis, body={})


# HeadingRule


def test_heading_problems():
    thesis = Thesis()
    thesis.front()
    thesis.chapter("1-BOB. ASOSLAR", new_page=False, space=0)
    thesis.body()
    thesis.paragraph_heading("1.1. Birinchi")
    thesis.body()
    thesis.paragraph_heading("1.3. Uchinchi")
    thesis.body()
    found = keys(thesis)
    assert {"heading.new_page", "heading.space_before", "heading.space_after"} <= found
    assert find(thesis, "heading.numbering").params["expected"] == "I bob"
    assert find(thesis, "heading.sequence").params == {"expected": "1.2", "actual": "1.3"}


@pytest.mark.parametrize(("mark_first", "reported"), [(True, False), (False, True)])
def test_chapter_moved_to_a_new_page_by_empty_lines(mark_first, reported):
    thesis = Thesis()
    thesis.front()
    thesis.add()
    chapter = thesis.chapter("I bob. Asoslar", new_page=False)
    # Word saves where a page began the last time it showed the document.
    mark = OxmlElement("w:lastRenderedPageBreak")
    text = chapter.runs[0]._r.find(qn("w:t"))
    text.addprevious(mark) if mark_first else text.addnext(mark)
    thesis.body()
    # LibreOffice may fit the same lines on the previous page.
    pages = PageMap(dict.fromkeys(range(len(thesis.doc.paragraphs)), 1), 1)
    assert ("heading.new_page" in keys(thesis, pages=pages)) is reported


def test_weak_heading_is_uncertain_and_not_fixable():
    thesis = Thesis()
    thesis.front()
    thesis.add("I bob. Asoslar")
    thesis.body()
    issue = find(thesis, "heading.unsure")
    assert issue.severity == "uncertain" and not issue.auto_fixable
    assert "heading.new_page" not in keys(thesis)


def test_heading_format():
    level1 = {"font": "Times New Roman", "size_pt": 16, "bold": True, "uppercase": True}
    thesis = Thesis()
    thesis.front()
    thesis.add("I bob. Asoslar", align="center", new_page=True)
    thesis.body()
    found = keys(thesis, headings={"level1": level1})
    assert {"heading.size", "heading.not_bold", "heading.not_uppercase"} <= found
    assert "heading.font" not in found


def test_font_of_headings_and_references():
    font = {"font": "Times New Roman", "size_pt": 14}
    thesis = Thesis()
    thesis.complete()
    changes = {"headings": {"level1": font, "level2": font}, "references": font}
    names = {"heading.font", "heading.size", "reference.font", "reference.size"}
    assert not names & keys(thesis, **changes)
    for paragraph in thesis.doc.paragraphs:
        if paragraph.text == "KIRISH" or paragraph.text.startswith(("1. Karimov", "1.1.")):
            paragraph.runs[0].font.name, paragraph.runs[0].font.size = "Arial", Pt(12)
    issues = {i.message_key: i for i in check(thesis, **changes).issues}
    assert names <= set(issues)
    assert issues["heading.font"].params == {"expected": "Times New Roman", "actual": "Arial"}
    assert issues["heading.font"].count == 2
    assert all(issues[name].auto_fixable for name in names)
    assert not any(".other_" in name for name in issues)


# TocRule, SectionRule, VolumeRule: completeness


def test_unfinished_work_is_reported():
    thesis = Thesis()
    thesis.front()
    thesis.chapters(1)
    thesis.paragraph_heading("1.3. Yozilmagan paragraf")
    result = check(thesis)
    found = {issue.message_key for issue in result.incomplete}
    assert found == {
        "section.missing",
        "heading.empty",
        "contents.not_in_text",
        "volume.chapters",
    }
    missing = {i.params["section"] for i in result.issues if i.message_key == "section.missing"}
    assert missing == {"conclusion", "references"}
    absent = [i.params["number"] for i in result.issues if i.message_key == "contents.not_in_text"]
    assert absent == ["2", "3"]  # Their paragraphs are not repeated.
    assert find(thesis, "volume.chapters").params == {"expected": 3, "actual": 1}


def test_optional_section_listed_but_not_written():
    thesis = Thesis()
    thesis.front([*CONTENTS, "ILOVALAR\t9"])
    thesis.chapters()
    thesis.back()
    issue = find(thesis, "contents.section_not_in_text")
    assert issue.params == {"section": "appendices"}


def test_section_without_text():
    thesis = Thesis().complete()
    thesis.section("ILOVALAR")
    issue = find(thesis, "section.empty")
    assert issue.params == {"section": "appendices"}


def test_title_with_letters_typed_apart():
    thesis = Thesis()
    thesis.add("DISSERTATSIYA", bold=True, align="center")
    thesis.section("M U N D A R I J A")
    for entry in CONTENTS:
        thesis.add(entry)
    thesis.number_pages()
    thesis.section("K I R I S H", new_page=False)
    thesis.body()
    thesis.chapters()
    thesis.section("X U L O S A   V A   T A K L I F L A R")
    thesis.body()
    thesis.section("FOYDALANILGAN ADABIYOTLAR RO‘YXATI")
    for number, source in enumerate(SOURCES, 1):
        thesis.add(f"{number}. {source}")
    assert keys(thesis) == {"contents.manual"}


@pytest.mark.parametrize(
    ("text", "closed"),
    [
        ("K I R I S H", "KIRISH"),
        ("X U L O S A   V A   T A K L I F L A R", "XULOSA VA TAKLIFLAR"),
        ("O ‘ Z B E K", "O‘ZBEK"),
        ("K I R I S H .", "KIRISH."),
        ("A B C tahlil", "A B C tahlil"),
        ("A B", "A B"),
        ("I BOB", "I BOB"),
        ("1 . 1 Tushunchalar", "1 . 1 Tushunchalar"),
    ],
)
def test_close_letters(text, closed):
    assert close_letters(text) == closed


def test_title_typed_apart_is_still_checked():
    thesis = Thesis().complete()
    thesis.section("I L O V A L A R", new_page=False)
    thesis.body()
    assert find(thesis, "section.new_page").params["section"] == "appendices"


def test_section_name_case_order_and_page():
    thesis = Thesis()
    thesis.front()
    thesis.section("Foydalanilgan adabiyotlar ro‘yxati", new_page=False)
    thesis.add("1. " + SOURCES[0])
    thesis.section("UMUMIY XULOSALAR")
    thesis.body()
    found = keys(thesis)
    assert {"section.not_uppercase", "section.new_page", "section.order"} <= found
    assert find(thesis, "section.name").params["expected"] == "XULOSA VA TAKLIFLAR"


def test_contents_and_text_differ():
    entries = [e for e in CONTENTS if not e.startswith("1.2")]
    entries[1] = "I BOB. BOSHQA NOM\t4"
    entries[2] = "1.1. Tushunchalar"
    thesis = Thesis()
    thesis.front(entries)
    thesis.chapters()
    thesis.back()
    assert find(thesis, "contents.missing_entry").params == {"number": "1.2"}
    assert find(thesis, "contents.title_mismatch").params == {"number": "1"}
    assert "contents.no_page" in keys(thesis)


def numbered_contents(entries) -> Thesis:
    """Typed contents whose lines are numbered by a Word list: "1. KIRISH  3"."""
    thesis = Thesis()
    thesis.add("DISSERTATSIYA", bold=True, align="center")
    thesis.section("MUNDARIJA")
    for entry in entries:
        thesis.doc.add_paragraph(entry, style="List Number")
    thesis.number_pages()
    thesis.section("KIRISH", new_page=False)
    thesis.body()
    thesis.chapters()
    thesis.back()
    return thesis


def test_contents_typed_as_a_numbered_list():
    assert keys(numbered_contents(CONTENTS)) == {"contents.manual"}


def test_numbered_list_contents_still_lacks_an_entry():
    entries = [e for e in CONTENTS if not e.startswith("2.2")]
    thesis = numbered_contents(entries)
    assert find(thesis, "contents.missing_entry").params == {"number": "2.2"}


def test_volume_and_contents_pages():
    thesis = Thesis().complete()
    paragraphs = [p.text for p in thesis.doc.paragraphs]
    introduction = [i for i, text in enumerate(paragraphs) if text == "KIRISH"][0]
    references = paragraphs.index("FOYDALANILGAN ADABIYOTLAR RO‘YXATI", introduction)
    total = len(paragraphs)
    pages = PageMap(
        {i: 1 if i == 0 else 2 if i < introduction else 3 + i - introduction for i in range(total)},
        total,
    )
    volume = {"max_pages": 5, "excluded_sections": ["title", "contents", "references"]}
    issue = find(thesis, "volume.too_long", pages=pages, volume=volume)
    assert issue.params == {"expected": 5, "actual": references - introduction}
    volume["max_pages"] = 500
    assert "volume.pages" in keys(thesis, pages=pages, volume=volume)
    volume["min_pages"] = 100
    assert "volume.too_short" in keys(thesis, pages=pages, volume=volume)
    assert "contents.page_mismatch" in keys(thesis, pages=pages)


# Captions


def test_table_captions():
    def content(thesis):
        thesis.table(None)
        thesis.table("1.2-jadval", align="left")
        thesis.table("2.3 jadval", below=True)

    thesis = with_chapters(content)
    found = keys(thesis)
    assert {"table.no_caption", "table.alignment", "table.position", "table.label"} <= found
    assert find(thesis, "table.number").params == {"expected": "1.1", "actual": "1.2"}


def test_figure_captions():
    def content(thesis):
        thesis.figure(None)
        thesis.figure("1-rasm. Tuzilma", above=True)

    found = keys(with_chapters(content))
    assert {"figure.no_caption", "figure.position", "figure.numbering"} <= found


def floating_figure(caption: str, *, fallback=False, same_paragraph=False):
    """A picture whose caption Word has put in a text box."""

    def content(thesis):
        paragraph = thesis.add(align="center")
        paragraph.add_run().add_picture(io.BytesIO(PNG), width=Mm(20))
        text_box(paragraph if same_paragraph else thesis.add(), caption, fallback=fallback)
        thesis.body()

    return with_chapters(content)


@pytest.mark.parametrize(
    ("fallback", "same_paragraph"), [(False, False), (True, False), (False, True)]
)
def test_caption_in_a_text_box(fallback, same_paragraph):
    thesis = floating_figure("1.1-rasm. Tuzilma", fallback=fallback, same_paragraph=same_paragraph)
    result = check(thesis)
    assert {issue.message_key for issue in result.issues} == {"contents.manual"}
    caption = analyze(read_document(DocxPackage(thesis.build())), config()).captions[0]
    assert (caption.numbers, caption.in_box) == ((1, 1), True)


def test_text_box_without_a_caption():
    assert "figure.no_caption" in keys(floating_figure("Manba: muallif ishlanmasi"))


def test_wrong_number_in_a_text_box_is_not_fixable():
    issue = find(floating_figure("1.4-rasm. Tuzilma"), "figure.number")
    assert issue.params == {"expected": "1.1", "actual": "1.4"}
    assert not issue.auto_fixable


def test_single_column_table_is_layout():
    def content(thesis):
        thesis.doc.add_table(rows=1, cols=3)
        thesis.body()

    assert "table.no_caption" not in keys(with_chapters(content))


# ReferenceRule


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("Matn [1].", ["1"]),
        ("Matn [2; 15-b.]", ["2"]),
        ("Matn [3-5]", ["3", "4", "5"]),
        ("Matn [1, 7; 9]", ["1", "7", "9"]),
        ("Matn [4: 20]", ["4"]),
        ("Matn [6, с. 12]", ["6"]),
        ("Oraliq [0; 1]", []),
        ("Massiv [a] va [2015-yil]", []),
    ],
)
def test_cited_numbers(text, numbers):
    assert cited_numbers(text) == numbers


BRACKETS = {"citation": "brackets", "order": "citation"}


def test_brackets_against_the_list():
    def content(thesis):
        thesis.body("Birinchi manba haqida [1; 12-b.] va yo‘q manba haqida [7]. " + LONG)

    thesis = with_chapters(content)
    assert find(thesis, "reference.not_in_list", references=BRACKETS).params == {"number": "7"}
    assert find(thesis, "reference.unused", references=BRACKETS).count == 1


def test_citation_order():
    def content(thesis):
        thesis.body("Avval [2], keyin [1]. " + LONG)

    assert "reference.citation_order" in keys(with_chapters(content), references=BRACKETS)


def test_citation_style():
    thesis = with_chapters(lambda t: t.body("Manba [1]. " + LONG))
    assert "reference.wrong_style" in keys(thesis)

    plain = Thesis()
    plain.front()
    plain.chapter("I BOB. ASOSLAR")
    plain.body()
    assert "reference.no_citations" in keys(plain)
    assert "reference.no_citations" in keys(plain, references=BRACKETS)


def test_footnotes_against_the_list():
    thesis = with_chapters(
        lambda t: t.body(note="Petrov V. Boshqa mavzudagi kitob. – M.: Nauka, 1999. – 12 b.")
    )
    thesis.add("3. Yusupov D. Ishlatilmagan asar haqida. – T.: Adib, 2001. – 90 b.")
    missing = find(thesis, "reference.note_not_in_list")
    assert (missing.severity, missing.count) == ("uncertain", 1)
    assert find(thesis, "reference.unused").count == 1


def test_explanations_and_repeated_notes_are_not_sources():
    def content(thesis):
        thesis.body(note="Bu atama muallif tomonidan kiritilgan.")
        thesis.body(note="O‘sha manba, 15-b.")

    assert "reference.note_not_in_list" not in keys(with_chapters(content))


def test_footnote_format():
    thesis = Thesis().complete()
    thesis.footnote_size = 12
    assert find(thesis, "reference.note_size").params == {"expected": 9, "actual": 12}


def test_same_source():
    assert same_source("Karimov A. Iqtisodiy islohotlar nazariyasi. 2015. 15-b.", SOURCES[0])
    assert same_source("Karimov A. Ko‘rsatilgan ish, 2015, 15-b.", SOURCES[0])
    assert not same_source("Saidov T. Tibbiyot tarixi. 2015. 15-b.", SOURCES[0])
    assert same_source("https://www.lex.uz/docs/1", "Qonun. http://lex.uz/docs/1/")


def test_list_size_and_order():
    thesis = with_chapters(lambda t: None)
    thesis.add("3. Aliyev S. Tarix fanidan ma’ruzalar. – T.: Fan, 2001. – 90 b.")
    changes = {"references": {"min_count": 20, "order": "alphabetical"}}
    assert find(thesis, "reference.too_few", **changes).params == {"expected": 20, "actual": 3}
    assert "reference.order" in keys(thesis, **changes)
