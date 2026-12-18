"""Opening untrusted files, effective formatting and recognition of the structure."""

import io
import zipfile

import pytest
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt

from docengine.document import read_document
from docengine.numbering import from_roman, to_roman
from docengine.package import OLE_MAGIC, DocumentError, DocxPackage
from docengine.structure import Role, analyze, parse_caption, parse_heading
from tests.thesis import LONG, Thesis, config, page_break, rewrite


def blocks_of(thesis: Thesis):
    return read_document(DocxPackage(thesis.build())).blocks


def structure_of(thesis: Thesis):
    return analyze(read_document(DocxPackage(thesis.build())), config())


def error_code(data: bytes) -> str:
    with pytest.raises(DocumentError) as error:
        DocxPackage(data)
    return error.value.code


def test_new_latin_letters():
    thesis = Thesis()
    thesis.section("KIRIŞ")
    thesis.body()
    thesis.section("FOYDALANILGAN ADABIYOTLAR RÖYXATI")
    starts = structure_of(thesis).sections
    assert [(s.key, s.exact) for s in starts] == [("introduction", True), ("references", True)]


# Opening


def test_not_docx_files_are_rejected():
    assert error_code(b"") == "not_docx"
    assert error_code(b"%PDF-1.7 something") == "not_docx"
    assert error_code(OLE_MAGIC + b"old doc") == "not_docx"
    empty = io.BytesIO()
    zipfile.ZipFile(empty, "w").close()
    assert error_code(empty.getvalue()) == "not_docx"


def test_encrypted_file_is_rejected():
    assert error_code(OLE_MAGIC + "EncryptedPackage".encode("utf-16-le")) == "encrypted"


def test_macros_are_rejected():
    data = Thesis().build()
    assert error_code(rewrite(data, {"word/vbaProject.bin": b"x"})) == "macros"
    macro_type = rewrite(
        data,
        {
            "[Content_Types].xml": lambda old: old.replace(
                b"</Types>", b"<!--macroEnabled--></Types>"
            )
        },
    )
    assert error_code(macro_type) == "macros"


def test_zip_bomb_is_rejected():
    data = rewrite(Thesis().build(), {"word/media/x.bin": b"\0" * (60 * 1024 * 1024)})
    assert len(data) < 200_000
    assert error_code(data) == "zip_bomb"


def test_external_entities_are_rejected():
    def inject(old: bytes) -> bytes:
        head, body = old.split(b"<w:document", 1)
        doctype = b'<!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        return head + doctype + b"<w:document" + body

    assert error_code(rewrite(Thesis().build(), {"word/document.xml": inject})) == "unsafe_xml"


def test_damaged_xml_is_rejected():
    assert error_code(rewrite(Thesis().build(), {"word/document.xml": b"<w:doc"})) == "damaged"


# Effective formatting


def test_format_comes_from_defaults_style_chain_and_direct():
    thesis = Thesis()
    styles = thesis.doc.styles
    parent = styles.add_style("Parent", 1)
    parent.base_style = styles["Normal"]
    parent.font.name, parent.font.bold = "Arial", True
    parent.paragraph_format.space_before = Pt(6)
    child = styles.add_style("Child", 1)
    child.base_style = parent
    child.font.size = Pt(11)
    thesis.add("Matn").style = child
    run = thesis.add("Matn").runs[0]
    run.font.size = Pt(8)

    styled, direct = blocks_of(thesis)
    run_format = styled.runs[0].format
    assert (run_format.ascii_font, run_format.size_pt) == ("Arial", 11)
    assert styled.format.before_pt == 6
    assert styled.format.line_spacing == 1.5  # From Normal, through both styles.
    assert direct.runs[0].format.size_pt == 8
    assert direct.runs[0].format.ascii_font == "Times New Roman"


def test_bold_in_character_style_is_switched_off_directly():
    thesis = Thesis()
    strong = thesis.doc.styles.add_style("Strong2", 2)
    strong.font.bold = True
    for bold in (None, False):
        run = thesis.add().add_run("Matn")
        run.style, run.bold = strong, bold
    by_style, switched_off = blocks_of(thesis)
    assert by_style.is_bold and not switched_off.is_bold


def test_theme_font_is_resolved():
    thesis = Thesis()
    fonts = thesis.add("Matn").runs[0]._r.get_or_add_rPr().get_or_add_rFonts()
    for slot in ("asciiTheme", "hAnsiTheme"):
        fonts.set(qn(f"w:{slot}"), "minorHAnsi")
    font = blocks_of(thesis)[0].runs[0].font
    assert font not in ("Times New Roman", "minorHAnsi", "")


def add_list(thesis, number_format, level_text):
    numbering = thesis.doc.part.numbering_part.element
    numbering.insert(
        0,
        parse_xml(
            f'<w:abstractNum {nsdecls("w")} w:abstractNumId="90"><w:lvl w:ilvl="0"><w:start '
            f'w:val="1"/><w:numFmt w:val="{number_format}"/><w:lvlText w:val="{level_text}"/>'
            f'<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>'
        ),
    )
    numbering.append(
        parse_xml(f'<w:num {nsdecls("w")} w:numId="90"><w:abstractNumId w:val="90"/></w:num>')
    )


def use_list(paragraph):
    properties = paragraph._p.get_or_add_pPr()
    properties.append(
        parse_xml(f'<w:numPr {nsdecls("w")}><w:ilvl w:val="0"/><w:numId w:val="90"/></w:numPr>')
    )


def test_automatic_numbers_become_labels():
    thesis = Thesis()
    add_list(thesis, "upperRoman", "%1 BOB.")
    for _ in range(2):
        use_list(thesis.add("NAZARIY ASOSLAR", bold=True, align="center"))
    first, second = blocks_of(thesis)
    assert (first.label, second.label) == ("I BOB.", "II BOB.")
    assert first.format.first_line_mm < 0
    assert [h.numbers for h in structure_of(thesis).headings] == [(1,), (2,)]


def test_deleted_text_is_ignored():
    thesis = Thesis()
    paragraph = thesis.add("Qoladi")
    deleted = OxmlElement("w:del")
    deleted.append(thesis.add("o‘chgan").runs[0]._r)
    paragraph._p.append(deleted)
    assert blocks_of(thesis)[0].text == "Qoladi"


def test_page_breaks():
    thesis = Thesis()
    first = thesis.add("Birinchi")
    page_break(first)
    thesis.add("Ikkinchi")
    thesis.add("Uchinchi")
    assert [b.starts_page for b in blocks_of(thesis)] == [False, True, False]


# Structure


def test_roman_numbers():
    assert [to_roman(n) for n in (1, 4, 9, 14, 40)] == ["I", "IV", "IX", "XIV", "XL"]
    assert from_roman("iii") == 3
    assert from_roman("IIX") is None


@pytest.mark.parametrize(
    ("text", "level", "numbers"),
    [
        ("I BOB. NAZARIY ASOSLAR", 1, (1,)),
        ("II. BOB", 1, (2,)),
        ("3-bob. Natijalar", 1, (3,)),
        ("ГЛАВА II. Анализ", 1, (2,)),
        ("ІІІ БОБ", 1, (3,)),
        ("1.2. Tushuncha", 2, (1, 2)),
        ("§ 2.1 Tahlil", 2, (2, 1)),
        ("2.1.3. Tahlil", 3, (2, 1, 3)),
    ],
)
def test_heading_text(text, level, numbers):
    heading = parse_heading(text)
    assert (heading.level, heading.numbers) == (level, numbers)


@pytest.mark.parametrize(
    "text",
    [
        "I bobda ko‘rilgan masala",
        "12.05.2020 yildagi qaror",
        "1.5% o‘sish",
        "Bobur davri",
        "2020 yil",
    ],
)
def test_text_that_is_not_a_heading(text):
    assert parse_heading(text) is None


def test_chapter_summary_is_not_a_chapter():
    assert parse_heading("I bob bo‘yicha xulosa").is_summary


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.1-jadval. Nomi", ("table", (1, 1))),
        ("Jadval 2", ("table", (2,))),
        ("2.3 – rasm. Nomi", ("figure", (2, 3))),
        ("Рис. 1.2. Название", ("figure", (1, 2))),
        ("1.1-jadvalda keltirilgan", None),
        ("Rasmiy hujjatlar", None),
    ],
)
def test_caption_text(text, expected):
    parsed = parse_caption(text)
    assert (parsed[:2] if parsed else None) == expected


def test_structure_of_complete_thesis():
    structure = structure_of(Thesis().complete())
    assert [s.key for s in structure.sections] == [
        "contents",
        "introduction",
        "conclusion",
        "references",
    ]
    assert len(structure.main_chapters) == 3
    assert [h.numbers for h in structure.headings if h.level == 2] == [
        (1, 1), (1, 2), (2, 1), (2, 2), (3, 1), (3, 2),
    ]  # fmt: skip
    assert len(structure.contents) == 12
    assert structure.contents[2].page == 4


def test_title_on_the_next_line_belongs_to_the_chapter():
    thesis = Thesis()
    thesis.chapter("I BOB")
    thesis.add("NAZARIY ASOSLAR", bold=True, align="center")
    thesis.body()
    structure = structure_of(thesis)
    assert structure.headings[0].title == "NAZARIY ASOSLAR"
    assert structure.roles[1] == Role.SUBHEADING


def test_list_items_are_not_headings():
    thesis = Thesis()
    thesis.chapter("I BOB. ASOSLAR")
    thesis.add("1.1 birinchi vazifa;", bold=True)
    thesis.add("1.2 oddiy matn qatori, hech qanday ajratilmagan")
    assert len(structure_of(thesis).headings) == 1


def test_summary_inside_a_chapter_is_not_the_conclusion():
    thesis = Thesis()
    thesis.front()
    thesis.chapter("I BOB. ASOSLAR")
    thesis.body()
    inner = thesis.add("Xulosa", bold=True, align="center")
    thesis.body()
    thesis.chapter("II BOB. TAHLIL")
    thesis.body()
    thesis.back()
    structure = structure_of(thesis)
    conclusion = structure.section("conclusion")
    texts = [p.text for p in thesis.doc.paragraphs]
    assert conclusion.index == texts.index("XULOSA VA TAKLIFLAR")
    assert conclusion.index != texts.index(inner.text)


def test_long_text_is_text():
    thesis = Thesis()
    thesis.chapter("I BOB. ASOSLAR")
    thesis.body(LONG)
    assert structure_of(thesis).roles[1] == Role.TEXT
