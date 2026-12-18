"""Proves that a fix changed the formatting only.

Both files are read again from their bytes. The only differences allowed are the number
changes written in the journal, typed contents replaced by automatic ones, and page numbers.
"""

import copy
import hashlib
from dataclasses import dataclass, field

from lxml import etree

from docengine.content import Piece, read_pieces, remove_page_fields
from docengine.document import Paragraph, body_blocks, read_document
from docengine.package import A, DocxPackage, M, W
from docengine.sections import effective_references, section_elements

NEW_PART = "ilmdosh"
_VML_IMAGE = "{urn:schemas-microsoft-com:vml}imagedata"
_RELATIONSHIPS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
# What the author used to mark a word. Fonts, sizes and capitals belong to the template.
_EMPHASIS = [
    W + tag
    for tag in ("b", "i", "u", "strike", "dstrike", "vertAlign", "position", "color", "highlight")
] + [W + "shd", W + "vanish"]
_FORMULAS = {M + "oMath", M + "oMathPara"}
_IMAGES = {W + "drawing", W + "pict", W + "object"}

Item = tuple[str, object]


class IntegrityError(Exception):
    """The fixed file differs in content, so it must not be given out. The code is safe to log."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Edit:
    """Characters start..end of a block of the original file were replaced."""

    block: int
    start: int
    end: int
    old: str
    new: str


@dataclass
class Journal:
    edits: list[Edit] = field(default_factory=list)
    # Blocks of typed contents that were replaced by an automatic table.
    contents: set[int] = field(default_factory=set)
    # Blocks whose boldness the template defines.
    bold: set[int] = field(default_factory=set)

    def replace(self, block: int, start: int, old: str, new: str) -> None:
        """Record a replacement. The start is a position in the text as it is now."""
        for edit in sorted(self.edits, key=lambda e: e.start):
            # Earlier replacements in the same block have moved the text after them.
            if edit.block == block and edit.start < start:
                start -= len(edit.new) - len(edit.old)
        self.edits.append(Edit(block, start, start + len(old), old, new))


@dataclass(frozen=True)
class _Block:
    index: int
    items: list[Item]
    label: str
    style: str | None
    furniture: object
    kind: str


def verify(before: DocxPackage, after: DocxPackage, journal: Journal) -> None:
    """Raises IntegrityError on any difference that is not allowed."""
    _verify_parts(before, after)
    known = _style_ids(before)
    old = [b for b in _read(before, known, False) if b.index not in journal.contents]
    new = _read(after, known, bool(journal.contents))
    edits: dict[int, list[Edit]] = {}
    for edit in journal.edits:
        edits.setdefault(edit.block, []).append(edit)
    for first, second in zip(old, new, strict=False):
        _compare(first, second, edits.pop(first.index, []), first.index in journal.bold)
    if len(old) != len(new) or edits:
        raise IntegrityError("text")
    _verify_notes(before, after, known)


def _compare(old: _Block, new: _Block, edits: list[Edit], any_bold: bool) -> None:
    if old.kind != new.kind:
        raise IntegrityError("text")
    if old.kind == "table":
        if old.items != new.items:
            raise IntegrityError("table")
    else:
        items: list[Item | None] = list(old.items)
        for edit in sorted(edits, key=lambda e: e.start, reverse=True):
            if "".join(str(value) for value, _ in old.items[edit.start : edit.end]) != edit.old:
                raise IntegrityError("text")
            items[edit.start : edit.end] = [(char, None) for char in edit.new]
        _compare_items(items, new.items, any_bold)
    if old.label != new.label or old.style != new.style:
        raise IntegrityError("numbering")
    if old.furniture != new.furniture:
        raise IntegrityError("header")


def _compare_items(old: list[Item], new: list[Item], any_bold: bool) -> None:
    for (value, emphasis), (new_value, new_emphasis) in zip(old, new, strict=False):
        if value != new_value:
            kinds = [v.split(":")[0] for v in (value, new_value) if len(v) > 1]
            raise IntegrityError(kinds[0] if kinds else "text")
        if emphasis is None:
            continue  # The journal wrote this character.
        if any_bold:
            emphasis, new_emphasis = emphasis[1:], new_emphasis[1:]
        if emphasis != new_emphasis:
            raise IntegrityError("format")
    if len(old) != len(new):
        raise IntegrityError("text")


def _read(package: DocxPackage, known: set[str], skip_contents: bool) -> list[_Block]:
    document = read_document(package)
    furniture = _furniture(package)
    result = []
    for block, element in zip(document.blocks, body_blocks(package.document), strict=True):
        around = furniture[block.section] if block.section < len(furniture) else None
        if not isinstance(block, Paragraph):
            items: list[Item] = [(_digest(package, element), None)]
            result.append(_Block(block.index, items, "", None, around, "table"))
            continue
        items = _items(package, element, known)
        if skip_contents and block.in_toc:
            continue
        if all(value.isspace() for value, _ in items) and not block.label:
            continue
        style = _origin(package, element.find(f"{W}pPr/{W}pStyle"), known)
        result.append(_Block(block.index, items, block.label, style, around, "paragraph"))
    return result


def _items(package: DocxPackage, paragraph: etree._Element, known: set[str]) -> list[Item]:
    emphasis: dict[etree._Element, tuple] = {}
    items: list[Item] = []
    for piece in read_pieces(paragraph):
        run = piece.run
        if run not in emphasis:
            emphasis[run] = _emphasis(package, run, known)
        items.append((_value(package, piece), emphasis[run]))
    return items


def _value(package: DocxPackage, piece: Piece) -> str:
    if piece.node.tag in (W + "t", W + "tab", W + "br", W + "cr", W + "noBreakHyphen"):
        return piece.char
    if piece.code:
        return f"text:{piece.code}"
    kind = "text"
    if piece.node.tag in _FORMULAS:
        kind = "formula"
    elif any(next(piece.node.iter(tag), None) is not None for tag in _IMAGES):
        kind = "image"
    return f"{kind}:{_digest(package, piece.node)}"


def _emphasis(package: DocxPackage, run: etree._Element, known: set[str]) -> tuple:
    properties = run.find(W + "rPr")
    if properties is None:
        return (None,) * (len(_EMPHASIS) + 1)
    values: list[object] = []
    for tag in _EMPHASIS:
        element = properties.find(tag)
        values.append(None if element is None else tuple(sorted(element.attrib.items())))
    return (*values, _origin(package, properties.find(W + "rStyle"), known))


def _origin(package: DocxPackage, reference: etree._Element | None, known: set[str]) -> str | None:
    """The style the author chose. A new style is based on it."""
    styles = _styles(package)
    style_id = reference.get(W + "val") if reference is not None else None
    if style_id not in styles:
        return _default_style(package)
    seen = set()
    while style_id not in known and style_id in styles and style_id not in seen:
        seen.add(style_id)
        based_on = styles[style_id].find(W + "basedOn")
        style_id = based_on.get(W + "val") if based_on is not None else None
    return style_id


def _digest(package: DocxPackage, element: etree._Element) -> str:
    """A hash of the element together with the pictures and objects it shows."""
    digest = hashlib.sha256(_canonical(element))
    for node in element.iter(A + "blip", _VML_IMAGE, "{*}OLEObject", "{*}chart"):
        for name, value in node.attrib.items():
            if name.startswith(_RELATIONSHIPS):
                _, target = package.relations.get(value, ("", ""))
                digest.update(package.read(target) if target in package.names() else b"?")
    return digest.hexdigest()


def _canonical(element: etree._Element) -> bytes:
    clean = copy.deepcopy(element)
    clean.tail = None
    for mark in list(clean.iter(W + "lastRenderedPageBreak")):
        mark.getparent().remove(mark)
    return etree.tostring(clean, method="c14n", exclusive=True)


# Headers and footers


def _furniture(package: DocxPackage) -> list[object]:
    """What the headers and footers of every section say, without page numbers."""
    cache: dict[str, object] = {}

    def content(relation_id: str) -> object:
        if relation_id not in cache:
            root = package.related_by_id(relation_id)
            if root is None:
                return None
            remove_page_fields(root)
            text = "".join(c for t in root.iter(W + "t") for c in t.text or "" if c.isalnum())
            images = sum(1 for _ in root.iter(A + "blip", _VML_IMAGE))
            cache[relation_id] = (text, images) if text or images else None
        return cache[relation_id]

    return [
        {slot: value for slot, rid in references.items() if (value := content(rid))}
        for references in effective_references(section_elements(package.document))
    ]


# Other parts


def _verify_parts(before: DocxPackage, after: DocxPackage) -> None:
    changed = {"[Content_Types].xml", before.document_name, _relations_name(before)}
    changed |= {before.related_name(kind) for kind in ("styles", "settings", "footnotes")}
    names = set(after.names())
    for name in before.names():
        if name not in names:
            raise IntegrityError("part")
        if name not in changed and before.read(name) != after.read(name):
            raise IntegrityError("part")
    if any(NEW_PART not in name for name in names - set(before.names())):
        raise IntegrityError("part")
    if any(after.relations.get(key) != value for key, value in before.relations.items()):
        raise IntegrityError("part")
    old_styles, new_styles = _styles(before), _styles(after)
    for style_id, style in old_styles.items():
        if style_id not in new_styles or _canonical(style) != _canonical(new_styles[style_id]):
            raise IntegrityError("style")


def _verify_notes(before: DocxPackage, after: DocxPackage, known: set[str]) -> None:
    old, new = before.related("footnotes"), after.related("footnotes")
    if old is None or new is None:
        if old is not new:
            raise IntegrityError("note")
        return
    if len(old) != len(new):
        raise IntegrityError("note")
    for first, second in zip(old, new, strict=True):
        if dict(first.attrib) != dict(second.attrib):
            raise IntegrityError("note")
        paragraphs = list(first.iter(W + "p")), list(second.iter(W + "p"))
        if len(paragraphs[0]) != len(paragraphs[1]):
            raise IntegrityError("note")
        for old_p, new_p in zip(*paragraphs, strict=True):
            if _items(before, old_p, known) != _items(after, new_p, known):
                raise IntegrityError("note")


def _relations_name(package: DocxPackage) -> str:
    folder, _, base = package.document_name.rpartition("/")
    return f"{folder}/_rels/{base}.rels".lstrip("/")


def _styles(package: DocxPackage) -> dict[str, etree._Element]:
    """Styles by id. Parsed once per package."""
    cached = getattr(package, "_integrity_styles", None)
    if cached is None:
        root = package.related("styles")
        found = root.iter(W + "style") if root is not None else ()
        cached = {style.get(W + "styleId", ""): style for style in found}
        package._integrity_styles = cached
    return cached


def _style_ids(package: DocxPackage) -> set[str]:
    return set(_styles(package))


def _default_style(package: DocxPackage) -> str | None:
    for style_id, style in _styles(package).items():
        if style.get(W + "type") == "paragraph" and style.get(W + "default") in ("1", "true"):
            return style_id
    return None
