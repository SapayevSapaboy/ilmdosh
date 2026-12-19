"""Lays out the plan of a work as a DOCX that follows a template of a university."""

import io
from dataclasses import dataclass, field

from docx import Document as new_document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

from docengine.fixes.fields import field as word_field
from docengine.template import Body, Heading, TemplateConfig

# Used where the template says nothing. They only make the page readable.
FONT, SIZE_PT, LINE_SPACING, INDENT_MM = "Times New Roman", 14, 1.5, 12.5
LIST_INDENT_MM = 7
ALIGNMENT = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}


@dataclass(frozen=True)
class PlanParagraph:
    title: str
    # A label and its items: questions, evidence, sources.
    lists: list[tuple[str, list[str]]] = field(default_factory=list)


@dataclass(frozen=True)
class PlanChapter:
    # With its number, such as "I bob. ...".
    title: str
    paragraphs: list[PlanParagraph]


@dataclass(frozen=True)
class PlanContent:
    """All texts come ready in the language of the work."""

    title: str
    topic: str
    details: list[tuple[str, str]]
    plan_title: str
    # Sections around the chapters, such as "Kirish".
    before: list[str]
    after: list[str]
    goal: tuple[str, str]
    tasks: tuple[str, list[str]]
    chapters: list[PlanChapter]
    notes: list[str]


def build_plan(content: PlanContent, config: TemplateConfig) -> bytes:
    document = new_document()
    _page(document.sections[0], config)
    _styles(document, config)

    for text in (content.title, content.topic):
        paragraph = document.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.first_line_indent = Mm(0)
        paragraph.add_run(text).bold = True
    for name, value in content.details:
        _labelled(document, name, value)

    _label(document, content.plan_title)
    _items(document, content.before)
    for chapter in content.chapters:
        _items(document, [chapter.title])
        _items(document, [paragraph.title for paragraph in chapter.paragraphs], level=1)
    _items(document, content.after)

    _labelled(document, *content.goal)
    _label(document, content.tasks[0])
    _items(document, [f"{n}. {task}" for n, task in enumerate(content.tasks[1], 1)])

    for chapter in content.chapters:
        document.add_paragraph(_case(chapter.title, config.headings.level1), style="Heading 1")
        for paragraph in chapter.paragraphs:
            document.add_paragraph(
                _case(paragraph.title, config.headings.level2), style="Heading 2"
            )
            for name, items in paragraph.lists:
                _label(document, name)
                _items(document, [f"– {item}" for item in items])
    for note in content.notes:
        document.add_paragraph().add_run(note).italic = True

    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _page(section, config: TemplateConfig) -> None:
    section.page_width, section.page_height = Mm(210), Mm(297)
    for side in ("top", "bottom", "left", "right"):
        value = getattr(config.page.margins, f"{side}_mm")
        if value is not None:
            setattr(section, f"{side}_margin", Mm(value))
    position = config.page.number_position or "bottom-center"
    place, side = position.split("-")
    part = section.header if place == "top" else section.footer
    paragraph = part.paragraphs[0]
    paragraph.alignment = ALIGNMENT[side]
    paragraph.paragraph_format.first_line_indent = Mm(0)
    for element in word_field("PAGE", "1"):
        paragraph._p.append(element)


def _styles(document, config: TemplateConfig) -> None:
    body = config.body
    normal = document.styles["Normal"]
    _font(normal, body.font or FONT, body.size_pt or SIZE_PT)
    layout = normal.paragraph_format
    layout.space_before = layout.space_after = Pt(0)
    layout.line_spacing = body.line_spacing or LINE_SPACING
    indent = body.first_line_indent_mm
    layout.first_line_indent = Mm(INDENT_MM if indent is None else indent)
    layout.alignment = ALIGNMENT[body.alignment or "justify"]
    for level, heading in ((1, config.headings.level1), (2, config.headings.level2)):
        _heading(document.styles[f"Heading {level}"], heading, body, centered=level == 1)


def _heading(style, heading: Heading, body: Body, centered: bool) -> None:
    _font(style, heading.font or body.font or FONT, heading.size_pt or body.size_pt or SIZE_PT)
    style.font.bold = heading.bold is not False
    style.font.color.rgb = RGBColor(0, 0, 0)
    layout = style.paragraph_format
    layout.space_before = Pt(12 if heading.space_before_pt is None else heading.space_before_pt)
    layout.space_after = Pt(12 if heading.space_after_pt is None else heading.space_after_pt)
    layout.keep_with_next = True
    layout.page_break_before = bool(heading.new_page)
    if centered:
        layout.alignment, layout.first_line_indent = WD_ALIGN_PARAGRAPH.CENTER, Mm(0)


def _font(style, name: str, size: float) -> None:
    style.font.name, style.font.size = name, Pt(size)
    fonts = style.element.get_or_add_rPr().find(qn("w:rFonts"))
    # The theme of the empty document would otherwise win over the name.
    for attribute in [key for key in fonts.attrib if key.endswith("Theme")]:
        del fonts.attrib[attribute]
    for script in ("ascii", "hAnsi", "cs", "eastAsia"):
        fonts.set(qn(f"w:{script}"), name)
    complex_size = OxmlElement("w:szCs")
    complex_size.set(qn("w:val"), str(round(size * 2)))
    properties = style.element.rPr
    for old in properties.findall(qn("w:szCs")):
        properties.remove(old)
    properties.find(qn("w:sz")).addnext(complex_size)


def _case(text: str, heading: Heading) -> str:
    return text.upper() if heading.uppercase else text


def _label(document, text: str) -> None:
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.keep_with_next = True
    paragraph.paragraph_format.space_before = Pt(6)
    paragraph.add_run(text).bold = True


def _labelled(document, name: str, value: str) -> None:
    paragraph = document.add_paragraph()
    paragraph.add_run(f"{name}: ").bold = True
    paragraph.add_run(value)


def _items(document, items: list[str], level: int = 0) -> None:
    for item in items:
        paragraph = document.add_paragraph(item)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
        paragraph.paragraph_format.left_indent = Mm(LIST_INDENT_MM * (level + 1))
        paragraph.paragraph_format.first_line_indent = Mm(0)
