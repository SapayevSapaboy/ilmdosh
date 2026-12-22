"""Builds sample dissertations in code, so that no real work is needed in the repository."""

import io
import re
import zipfile

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Mm, Pt

from docengine.template import TemplateConfig

LONG = "Tadqiqot jarayonida olingan natijalar tahlil qilindi va tegishli xulosalar chiqarildi. " * 3
SOURCES = [
    "Karimov A. Iqtisodiy islohotlar nazariyasi. – T.: Fan, 2015. – 210 b.",
    "Saidova B. Mintaqaviy bozorlar rivojlanishi. – T.: Universitet, 2018. – 150 b.",
]
ALIGN = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}


def config(**changes) -> TemplateConfig:
    """Requirements close to a real template. Keyword arguments replace whole parts."""
    names = {
        "contents": "MUNDARIJA",
        "introduction": "KIRISH",
        "conclusion": "XULOSA VA TAKLIFLAR",
        "references": "FOYDALANILGAN ADABIYOTLAR RO‘YXATI",
        "appendices": "ILOVALAR",
    }
    order = ["title", "contents", "introduction", "main", "conclusion", "references", "appendices"]
    sections = [
        {"key": key, "required": key != "appendices"}
        | (
            {"names": {"uz-latn": [names[key]]}, "uppercase": True, "new_page": True}
            if key in names
            else {}
        )
        for key in order
    ]
    chapter = {"numbering": "{roman} bob", "new_page": True}
    spacing = {"space_before_pt": 12, "space_after_pt": 12}
    caption = {"numbering": "by_chapter"}
    data = {
        "page": {
            "size": "A4",
            "margins": {"top_mm": 20, "bottom_mm": 20, "left_mm": 30, "right_mm": 20},
            "number_position": "bottom-center",
            "number_from_section": "introduction",
            "number_from_value": 3,
        },
        "body": {
            "font": "Times New Roman",
            "size_pt": 14,
            "line_spacing": 1.5,
            "first_line_indent_mm": 12.5,
            "alignment": "justify",
        },
        "headings": {
            "level1": chapter | spacing,
            "level2": {"numbering": "{chapter}.{index}"} | spacing,
        },
        "sections": sections,
        "tables": caption
        | {"label": "{chapter}.{index}-jadval", "position": "above", "alignment": "right"},
        "figures": caption | {"label": "{chapter}.{index}-rasm", "position": "below"},
        "references": {
            "citation": "footnote",
            "footnote_font": "Times New Roman",
            "footnote_size_pt": 9,
        },
        "volume": {"min_chapters": 3, "max_pages": 80, "excluded_sections": ["title", "contents"]},
    }
    return TemplateConfig.model_validate(data | changes)


class Thesis:
    """A document that follows config(). Tests break one thing at a time."""

    def __init__(self) -> None:
        self.doc = Document()
        normal = self.doc.styles["Normal"]
        normal.font.name, normal.font.size = "Times New Roman", Pt(14)
        normal.paragraph_format.line_spacing = 1.5
        normal.paragraph_format.space_after = Pt(0)
        self._setup(self.doc.sections[0])
        self.footnote_size = 9

    @staticmethod
    def _setup(section) -> None:
        section.page_width, section.page_height = Mm(210), Mm(297)
        section.left_margin, section.right_margin = Mm(30), Mm(20)
        section.top_margin = section.bottom_margin = Mm(20)

    def add(self, text="", *, bold=False, align="left", new_page=False, space=None, note=None):
        paragraph = self.doc.add_paragraph()
        if new_page:
            paragraph.paragraph_format.page_break_before = True
        paragraph.alignment = ALIGN[align]
        if space is not None:
            paragraph.paragraph_format.space_before = Pt(space)
            paragraph.paragraph_format.space_after = Pt(space)
        paragraph.add_run(text).bold = bold
        if note:
            paragraph.add_run(f"{{{{note:{note}}}}}")
        return paragraph

    def body(self, text=LONG, note=None):
        paragraph = self.add(text, align="justify", note=note)
        paragraph.paragraph_format.first_line_indent = Mm(12.5)
        return paragraph

    def section(self, name, new_page=True):
        return self.add(name, bold=True, align="center", new_page=new_page)

    def chapter(self, text, new_page=True, space=12):
        return self.add(text, bold=True, align="center", new_page=new_page, space=space)

    def paragraph_heading(self, text, space=12):
        return self.add(text, bold=True, align="center", space=space)

    def table(self, caption="1.1-jadval", align="right", below=False):
        if caption and not below:
            self.add(caption, align=align)
            self.add("Asosiy ko‘rsatkichlar", bold=True, align="center")
        table = self.doc.add_table(rows=3, cols=2)
        for row in table.rows:
            for cell in row.cells:
                cell.text = "12"
        if caption and below:
            self.add(caption, align=align)
        self.body()
        return table

    def figure(self, caption="1.1-rasm. Tuzilma", above=False):
        if caption and above:
            self.add(caption, align="center")
        self.add(align="center").add_run().add_picture(io.BytesIO(PNG), width=Mm(20))
        if caption and not above:
            self.add(caption, align="center")
        self.body()

    def number_pages(self, start=3, align="center"):
        """Start a new section here, with numbers from it onwards."""
        section = self.doc.add_section(WD_SECTION.NEW_PAGE)
        self._setup(section)
        section.footer.is_linked_to_previous = False
        add_page_number(section.footer, align)
        number = OxmlElement("w:pgNumType")
        number.set(qn("w:start"), str(start))
        section._sectPr.append(number)
        return section

    def front(self, entries=None):
        self.add("DISSERTATSIYA", bold=True, align="center")
        self.section("MUNDARIJA")
        for entry in entries or CONTENTS:
            self.add(entry)
        self.number_pages()
        self.section("KIRISH", new_page=False)
        self.body()

    def chapters(self, count=3):
        for number, roman in enumerate(("I", "II", "III")[:count], 1):
            self.chapter(f"{roman} BOB. NAZARIY ASOSLAR {roman}")
            for index in (1, 2):
                self.paragraph_heading(f"{number}.{index}. Tushunchalar {number}{index}")
                self.body(note=SOURCES[index - 1])

    def back(self):
        self.section("XULOSA VA TAKLIFLAR")
        self.body()
        self.section("FOYDALANILGAN ADABIYOTLAR RO‘YXATI")
        for number, source in enumerate(SOURCES, 1):
            self.add(f"{number}. {source}")

    def complete(self):
        self.front()
        self.chapters()
        self.back()
        return self

    def build(self) -> bytes:
        output = io.BytesIO()
        self.doc.save(output)
        return _with_footnotes(output.getvalue(), self.footnote_size)


CONTENTS = [
    "KIRISH\t3",
    "I BOB. NAZARIY ASOSLAR I\t4",
    "1.1. Tushunchalar 11\t4",
    "1.2. Tushunchalar 12\t4",
    "II BOB. NAZARIY ASOSLAR II\t5",
    "2.1. Tushunchalar 21\t5",
    "2.2. Tushunchalar 22\t5",
    "III BOB. NAZARIY ASOSLAR III\t6",
    "3.1. Tushunchalar 31\t6",
    "3.2. Tushunchalar 32\t6",
    "XULOSA VA TAKLIFLAR\t7",
    "FOYDALANILGAN ADABIYOTLAR RO‘YXATI\t8",
]


def add_page_number(footer, align="center"):
    paragraph = footer.paragraphs[0]
    paragraph.alignment = ALIGN[align]
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), " PAGE ")
    paragraph._p.append(field)


def text_box(paragraph, *lines: str, fallback: bool = False):
    """A floating text box anchored in the paragraph, as Word makes for a caption.

    With fallback the box is written twice, in the new and in the old form, as Word saves it.
    """
    body = "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in lines)
    old = (
        '<w:pict><v:shape style="width:200pt;height:20pt"><v:textbox>'
        f"<w:txbxContent>{body}</w:txbxContent></v:textbox></v:shape></w:pict>"
    )
    content = old
    if fallback:
        new = (
            '<w:drawing><wp:anchor><a:graphic><a:graphicData uri="http://schemas.microsoft.com/'
            'office/word/2010/wordprocessingShape"><wps:wsp><wps:txbx>'
            f"<w:txbxContent>{body}</w:txbxContent></wps:txbx></wps:wsp></a:graphicData>"
            "</a:graphic></wp:anchor></w:drawing>"
        )
        content = (
            '<mc:AlternateContent><mc:Choice Requires="wps">'
            f"{new}</mc:Choice><mc:Fallback>{old}</mc:Fallback></mc:AlternateContent>"
        )
    namespaces = nsdecls("w", "wp", "a") + (
        ' xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'
        ' xmlns:v="urn:schemas-microsoft-com:vml"'
        ' xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"'
    )
    paragraph._p.append(parse_xml(f"<w:r {namespaces}>{content}</w:r>"))


def page_break(paragraph):
    paragraph.add_run().add_break(WD_BREAK.PAGE)


def rewrite(data: bytes, changes: dict[str, object]) -> bytes:
    """Replace or add zip parts; a callable receives the old content."""
    source, output = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            change = changes.get(name)
            old = source.read(name)
            target.writestr(
                name, old if change is None else change(old) if callable(change) else change
            )
        for name in changes.keys() - set(source.namelist()):
            target.writestr(name, changes[name])
    return output.getvalue()


def _with_footnotes(data: bytes, size_pt: float) -> bytes:
    """python-docx cannot write footnotes, so "{{note:...}}" marks are replaced by real ones."""
    notes: list[str] = []

    def reference(match: re.Match[str]) -> str:
        notes.append(match.group(1))
        return f'<w:footnoteReference w:id="{len(notes)}"/>'

    document = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode()
    document = re.sub(r"<w:t(?: [^>]*)?>\{\{note:(.*?)\}\}</w:t>", reference, document)
    if not notes:
        return data
    xml = "".join(
        f'<w:footnote w:id="{number}"><w:p><w:r><w:rPr><w:sz w:val="{int(size_pt * 2)}"/></w:rPr>'
        f"<w:t>{text}</w:t></w:r></w:p></w:footnote>"
        for number, text in enumerate(notes, 1)
    )
    namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    xml = f'<w:footnotes xmlns:w="{namespace}">{xml}</w:footnotes>'
    relation = (
        '<Relationship Id="rIdNotes" Target="footnotes.xml" Type="http://schemas.openxmlformats.org'
        '/officeDocument/2006/relationships/footnotes"/></Relationships>'
    )
    content_type = (
        '<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-'
        'officedocument.wordprocessingml.footnotes+xml"/></Types>'
    )
    return rewrite(
        data,
        {
            "word/document.xml": document.encode(),
            "word/footnotes.xml": xml.encode(),
            "word/_rels/document.xml.rels": lambda old: old.replace(
                b"</Relationships>", relation.encode()
            ),
            "[Content_Types].xml": lambda old: old.replace(b"</Types>", content_type.encode()),
        },
    )


PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
    "0000000c49444154789c63606060000000040001f61738550000000049454e44ae426082"
)
