"""Replaces typed contents by a table of contents that Word updates itself."""

from dataclasses import dataclass

from lxml import etree

from docengine.content import OBJECT, read_pieces
from docengine.document import Paragraph
from docengine.fixes.editor import Editor, put, twips
from docengine.fixes.fields import field_end, field_start, text_run
from docengine.numbering import Numbering
from docengine.package import W
from docengine.sections import section_elements
from docengine.structure import Role, normalize
from docengine.template import SectionKey

CODE = r'TOC \o "1-3" \h \z \u'
LEVELS = 3
# An outline level that Word treats as ordinary text.
NO_LEVEL = 9


@dataclass(frozen=True)
class Entry:
    """A line of the new contents whose page is not known yet."""

    block: int
    page: etree._Element


def replace_contents(editor: Editor) -> tuple[list[Entry], list[int]]:
    """The new lines, and the old lines for which the text has no heading.

    There are no new lines when the typed contents cannot be replaced safely.
    """
    region = _region(editor)
    levels = _outline_levels(editor)
    others, lost = _unrecognised(editor, set(levels))
    levels |= dict.fromkeys(others, 0)
    if not region or not any(level < LEVELS for level in levels.values()):
        return [], []
    blocks = editor.context.document.blocks
    for index, level in levels.items():
        if blocks[index].format.outline_level != level and (
            level < LEVELS or blocks[index].format.outline_level is not None
        ):
            editor.set_format(index, _style_name(level), outline=level)

    styles = _contents_styles(editor)
    first = editor.blocks[region[0]]
    position = etree.Element(W + "p")
    first.addprevious(position)
    entries, paragraph = [], None
    for number, index in enumerate(i for i in sorted(levels) if levels[i] < LEVELS):
        name = f"_Toc{900_000_000 + index}"
        _add_bookmark(editor, editor.blocks[index], name, index)
        paragraph = _paragraph(editor, styles[levels[index] + 1])
        if number == 0:
            paragraph.extend(field_start(CODE))
        link = etree.SubElement(paragraph, W + "hyperlink", {W + "anchor": name})
        link.append(text_run(" ".join(blocks[index].full_text.split()) + "\t"))
        link.extend(field_start(f"PAGEREF {name} \\h"))
        page = text_run("")
        link.append(page)
        link.append(field_end())
        position.addprevious(paragraph)
        entries.append(Entry(index, page))
    assert paragraph is not None
    paragraph.append(field_end())
    position.getparent().remove(position)

    _remove(editor, region)
    editor.journal.contents.update(region)
    editor.update_fields_on_open()
    return entries, lost


def set_page(entry: Entry, page: int) -> None:
    text = etree.SubElement(entry.page, W + "t")
    text.text = str(page)


def _region(editor: Editor) -> list[int]:
    """Blocks of the typed contents. Every one must really look like a line of contents."""
    context = editor.context
    structure, blocks = context.structure, context.document.blocks
    region = [i for i, role in enumerate(structure.roles) if role == Role.CONTENTS]
    entries = {e.index: e for e in structure.contents if e.identity or e.page is not None}
    titles = [_letters(h.title) for h in structure.headings]
    known = [
        i
        for i in region
        if i in entries
        or isinstance(blocks[i], Paragraph)
        and any(_letters(blocks[i].text) in title for title in titles)
    ]
    if not known:
        return []
    region = [i for i in region if i <= known[-1]]
    if _list_goes_on(editor, region):
        return []  # Removing a list item would change the numbers after it.
    for index in region:
        for paragraph in editor.blocks[index].iter(W + "p"):
            if any(p.char == OBJECT and not p.code for p in read_pieces(paragraph)):
                return []
    return region


def _list_goes_on(editor: Editor, region: list[int]) -> bool:
    """Whether a Word list that numbers the contents lines continues later in the text."""
    numbering = Numbering(editor.package.related("numbering"))

    def lists(index: int) -> set[str]:
        found = set()
        for paragraph in editor.blocks[index].iter(W + "p"):
            num_pr = paragraph.find(f"{W}pPr/{W}numPr")
            if num_pr is None:
                style = editor.sheet.paragraph_style(paragraph)
                num_pr = editor.sheet.style_numbering(style)
            found.add(numbering.list_of(num_pr))
        return found - {None}

    own = set().union(*(lists(index) for index in region))
    after = range(region[-1] + 1, len(editor.blocks))
    return bool(own) and any(own & lists(index) for index in after)


def _outline_levels(editor: Editor) -> dict[int, int]:
    """The level of every paragraph that must, or must not, be listed. Counted from 0."""
    context = editor.context
    structure, blocks = context.structure, context.document.blocks
    listed = {entry.identity for entry in structure.contents if entry.identity}
    contents = structure.section(SectionKey.CONTENTS)
    contents_index = contents.index if contents else -1
    levels: dict[int, int] = {}
    for block in blocks:
        if not isinstance(block, Paragraph) or block.is_empty:
            continue
        level = block.format.outline_level
        if level is None or level >= LEVELS or structure.roles[block.index] == Role.CONTENTS:
            continue
        before = structure.zones[block.index] in (SectionKey.TITLE, SectionKey.CONTENTS)
        levels[block.index] = NO_LEVEL if before else level
    for heading in structure.headings:
        identity = (heading.level, heading.numbers, heading.is_summary)
        if heading.confident or identity in listed:
            level = 1 if heading.is_summary else heading.level - 1
            for index in (heading.index, *heading.title_lines):
                levels[index] = level
    for start in structure.sections:
        if start.key == SectionKey.CONTENTS:
            levels[start.index] = NO_LEVEL
        elif start.index > contents_index or (start.key,) in listed:
            levels[start.index] = 0
    return levels


def _unrecognised(editor: Editor, listed: set[int]) -> tuple[list[int], list[int]]:
    """Lines that are neither a section nor a numbered heading, found in the text by their words."""
    context = editor.context
    roles, blocks = context.structure.roles, context.document.blocks
    found, lost = [], []
    for entry in context.structure.contents:
        if entry.identity or not _letters(entry.title):
            continue
        heading = next(
            (
                b.index
                for b in blocks[entry.index + 1 :]
                if isinstance(b, Paragraph)
                and roles[b.index] in (Role.TEXT, Role.SUBHEADING)
                and _letters(b.text) == _letters(entry.title)
            ),
            None,
        )
        if heading is None:
            lost.append(entry.index)
        elif heading not in listed:
            found.append(heading)
    return found, lost


def _style_name(level: int) -> str:
    return f"Heading {level + 1}" if level < LEVELS else "Title"


def _contents_styles(editor: Editor) -> dict[int, str]:
    body = editor.context.config.body
    values = {"before_pt": 0, "after_pt": 0, "alignment": "left", "bold": False, "caps": False}
    values |= {k: v for k in ("font", "size_pt", "line_spacing") if (v := getattr(body, k))}
    return {level: editor.add_contents_style(level, values) for level in range(1, LEVELS + 1)}


def _paragraph(editor: Editor, style: str) -> etree._Element:
    paragraph = etree.Element(W + "p")
    properties = etree.SubElement(paragraph, W + "pPr")
    put(properties, "pStyle", val=style)
    tabs = put(properties, "tabs")
    width = {W + "val": "right", W + "leader": "dot", W + "pos": twips(_text_width(editor))}
    etree.SubElement(tabs, W + "tab", width)
    return paragraph


def _text_width(editor: Editor) -> float:
    contents = editor.context.structure.contents[0].index
    number = editor.context.document.blocks[contents].section
    section = section_elements(editor.document)[number]
    page = editor.context.document.sections[number]
    margins = section.find(W + "pgMar")
    sides = [
        float(margins.get(W + s, "0")) if margins is not None else 0 for s in ("left", "right")
    ]
    return (page.width_mm or 210) - sum(sides) * 25.4 / 1440


def _add_bookmark(editor: Editor, paragraph: etree._Element, name: str, index: int) -> None:
    ids = {W + "id": str(900_000_000 + index)}
    start = etree.Element(W + "bookmarkStart", ids | {W + "name": name})
    paragraph.insert(1 if paragraph.find(W + "pPr") is not None else 0, start)
    paragraph.append(etree.Element(W + "bookmarkEnd", ids))


def _remove(editor: Editor, region: list[int]) -> None:
    """Delete typed lines, but keep the breaks and bookmarks they carry."""
    for index in range(region[0], region[-1] + 1):
        element = editor.blocks[index]
        block = editor.context.document.blocks[index]
        if index not in region and not (isinstance(block, Paragraph) and block.is_empty):
            continue
        marks = [m for m in element.iter(W + "bookmarkStart", W + "bookmarkEnd")]
        breaks = [b for b in element.iter(W + "br") if b.get(W + "type") == "page"]
        if element.tag == W + "p" and (element.find(f"{W}pPr/{W}sectPr") is not None or breaks):
            for node in list(element):
                if node.tag != W + "pPr" and node not in marks:
                    element.remove(node)
            if breaks:
                run = etree.SubElement(element, W + "r")
                etree.SubElement(run, W + "br", {W + "type": "page"})
            continue
        for mark in marks:
            element.addprevious(mark)
        element.getparent().remove(element)


def _letters(text: str) -> str:
    return "".join(c for c in normalize(text) if c.isalnum())
