"""Margins, page breaks and page numbers."""

import copy

from lxml import etree

from docengine.content import read_pieces, remove_page_fields
from docengine.document import Paragraph, body_blocks
from docengine.fixes.editor import Editor, child, put, twips
from docengine.fixes.fields import field
from docengine.package import W
from docengine.sections import (
    KINDS,
    PLACES,
    RELATION_ID,
    References,
    effective_references,
    gutter_side,
    section_elements,
)
from docengine.structure import starts_page
from docengine.styles import is_on


def set_margins(editor: Editor, sides: dict[int, dict[str, float]]) -> None:
    """Margins by section number and side, in millimetres, the gutter included."""
    sections = section_elements(editor.document)
    settings = editor.package.related("settings")
    for number, values in sides.items():
        margins = sections[number].find(W + "pgMar")
        for side, value in values.items():
            margins.set(W + side, twips(value))
            if side == gutter_side(settings, sections[number]):
                # Otherwise the gutter would be added to the new margin.
                margins.set(W + "gutter", "0")


def needs_page_break(editor: Editor) -> list[int]:
    """Chapters and sections that must open a page but have no real page break.

    Empty lines may keep them at the top of a page now, but not after the other fixes.
    """
    context = editor.context
    wanted = {s.key for s in context.config.sections or [] if s.new_page}
    indexes = [s.index for s in context.structure.sections if s.key in wanted]
    if context.config.headings.level1.new_page:
        indexes += [h.index for h in context.structure.main_chapters if h.confident]
    blocks = context.document.blocks
    return [i for i in sorted(indexes) if i > 0 and not starts_page(blocks, i)]


def start_new_page(editor: Editor, index: int) -> None:
    editor.remove_empty_before(editor.blocks[index])
    editor.set_format(index, _name(editor, index), page_break=True)


def fix_page_numbers(editor: Editor) -> None:
    """Number the pages from the required section, at the required place."""
    page = editor.context.config.page
    key = page.number_from_section
    start = editor.context.structure.section(key) if key else None
    if page.number_position is None or (key and start is None):
        return
    if start:
        _begin_section(editor, start.index)
    sections = section_elements(editor.document)
    first = _section_of(editor, editor.blocks[start.index], sections) if start else 0
    references = effective_references(sections)
    numbers = _PageNumbers(editor, page.number_position)
    original = editor.context.document.sections
    added = len(sections) - len(original)
    for position, (section, used) in enumerate(zip(sections, references, strict=True)):
        if position < first:
            used = {slot: numbers.without(slot[0], rid) for slot, rid in used.items()}
        elif original[position - added].number_position != page.number_position:
            used = numbers.placed(used)
        _write_references(section, used)
        number = section.find(W + "pgNumType")
        if position == first and page.number_from_value and start:
            put(section, "pgNumType", _AFTER_NUMBERS, start=str(page.number_from_value))
            section.find(W + "pgNumType").attrib.pop(W + "fmt", None)
        elif position > first and number is not None:
            number.attrib.pop(W + "start", None)
    if start:
        title_page = sections[first].find(W + "titlePg")
        if title_page is not None:
            sections[first].remove(title_page)


_AFTER_NUMBERS = (
    "cols formProt vAlign noEndnote titlePg textDirection bidi rtlGutter docGrid printerSettings "
    "sectPrChange"
).split()


class _PageNumbers:
    """Makes new headers and footers. The existing ones are never changed."""

    def __init__(self, editor: Editor, position: str) -> None:
        self._editor = editor
        self._place = "header" if position.startswith("top") else "footer"
        self._alignment = position.split("-")[1]
        settings = editor.package.related("settings")
        even = settings.find(W + "evenAndOddHeaders") if settings is not None else None
        self._even = even is not None and is_on(even.get(W + "val", "1"))
        self._made: dict[tuple[str, str, bool], str] = {}

    def without(self, place: str, relation_id: str) -> str:
        return self._make(place, relation_id, False)

    def placed(self, used: References) -> References:
        result = {slot: self.without(slot[0], rid) for slot, rid in used.items()}
        for kind in KINDS:
            if kind == "default" or (kind == "even" and self._even):
                slot = (self._place, kind)
                result[slot] = self._make(self._place, used.get(slot, ""), True)
            elif kind == "first" and (slot := (self._place, kind)) in used:
                # A first page that showed its number keeps showing it.
                root = self._editor.package.related_by_id(used[slot])
                shown = root is not None and remove_page_fields(root)
                result[slot] = self._make(self._place, used[slot], shown)
        return result

    def _make(self, place: str, relation_id: str, numbered: bool) -> str:
        key = (place, relation_id, numbered)
        if key not in self._made:
            self._made[key] = self._new_part(place, relation_id, numbered)
        return self._made[key]

    def _new_part(self, place: str, relation_id: str, numbered: bool) -> str:
        package = self._editor.package
        root = package.related_by_id(relation_id)
        if root is None:
            root = etree.Element(W + ("hdr" if place == "header" else "ftr"), nsmap={"w": W[1:-1]})
        elif not remove_page_fields(root) and not numbered:
            return relation_id
        for paragraph in root.findall(W + "p"):
            if not read_pieces(paragraph) and numbered:
                root.remove(paragraph)
        if numbered:
            number = self._number_paragraph()
            root.insert(0, number) if place == "header" else root.append(number)
        if root.find(W + "p") is None:
            etree.SubElement(root, W + "p")
        _, source = package.relations.get(relation_id, ("", None))
        return self._editor.add_furniture(place, root, source)

    def _number_paragraph(self) -> etree._Element:
        editor = self._editor
        values = {"alignment": self._alignment, "first_line_mm": 0}
        if font := editor.context.config.body.font:
            values["font"] = font
        paragraph = etree.Element(W + "p")
        base = editor.sheet.default_paragraph
        style = editor.derive("paragraph", base, "Page Number", values)
        put(child(paragraph, "pPr"), "pStyle", val=style)
        paragraph.extend(field("PAGE", "1"))
        return paragraph


def _begin_section(editor: Editor, index: int) -> None:
    """Make the block the first one of a section that starts on a new page."""
    start = editor.blocks[index]
    sections = section_elements(editor.document)
    number = _section_of(editor, start, sections)
    own = sections[number]
    before = _previous_block(editor, start)
    if before is not None and before.find(f"{W}pPr/{W}sectPr") is None:
        editor.remove_empty_before(start)
        front = copy.deepcopy(own)
        previous = start.getprevious()
        usable = previous is not None and previous.tag == W + "p"
        if not usable or previous.find(f"{W}pPr/{W}sectPr") is not None:
            previous = etree.Element(W + "p")
            start.addprevious(previous)
        properties = child(previous, "pPr")
        change = properties.find(W + "pPrChange")
        if change is not None:
            change.addprevious(front)
        else:
            properties.append(front)
    kind = own.find(W + "type")
    if kind is not None:
        own.remove(kind)  # Without a type the section starts on a new page.
    _drop_own_break(editor, index)


def _drop_own_break(editor: Editor, index: int) -> None:
    """The section itself opens the page, so another break would leave an empty one."""
    block, element = editor.context.document.blocks[index], editor.blocks[index]
    for item in list(element.iter(W + "br")):
        if item.get(W + "type") == "page" and not any(
            text.text
            for text in item.xpath("preceding::*[local-name()='t']")
            if element in text.iterancestors()
        ):
            item.getparent().remove(item)
    if isinstance(block, Paragraph) and block.format.page_break_before:
        editor.set_format(index, _name(editor, index), page_break=False)


def _previous_block(editor: Editor, start: etree._Element) -> etree._Element | None:
    previous = None
    for element in body_blocks(editor.document):
        if element is start:
            return previous
        previous = element
    return None


def _section_of(editor: Editor, element: etree._Element, sections: list[etree._Element]) -> int:
    """The number of the section that contains the element."""
    order = {node: position for position, node in enumerate(editor.document.iter())}
    return next(n for n, section in enumerate(sections) if order[section] > order[element])


def _write_references(section: etree._Element, used: References) -> None:
    for place in PLACES:
        for old in section.findall(f"{W}{place}Reference"):
            section.remove(old)
    for number, ((place, kind), relation_id) in enumerate(sorted(used.items())):
        reference = etree.Element(
            f"{W}{place}Reference", {W + "type": kind, RELATION_ID: relation_id}
        )
        section.insert(number, reference)


def _name(editor: Editor, index: int) -> str:
    structure = editor.context.structure
    level = next((h.level for h in structure.headings if h.index == index), 1)
    return f"Heading {level}"
