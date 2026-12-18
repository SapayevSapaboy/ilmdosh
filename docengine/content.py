"""The content of a paragraph piece by piece: every character and every object, in order."""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from lxml import etree

from docengine.package import W

OBJECT = "\ufffc"
# Containers whose children belong to the paragraph.
_WRAPPERS = {
    W + tag for tag in ("r", "ins", "moveTo", "hyperlink", "smartTag", "customXml", "sdt")
} | {W + "sdtContent", W + "dir", W + "bdo"}
# Formatting, marks and the layout remembered by Word.
_IGNORED = {
    W + tag
    for tag in (
        "pPr",
        "rPr",
        "sdtPr",
        "sdtEndPr",
        "smartTagPr",
        "customXmlPr",
        "lastRenderedPageBreak",
        "proofErr",
        "bookmarkStart",
        "bookmarkEnd",
    )
}
# Fields that Word calculates and a fix may add or replace.
_GENERATED = {"SEQ", "STYLEREF", "TOC", "PAGEREF", "PAGE"}
_PAGE_FIELD = re.compile(r"\bPAGE\b")


@dataclass(frozen=True)
class Piece:
    """A character of the text, or an object with OBJECT as its character."""

    char: str
    node: etree._Element
    offset: int = 0
    # The instruction of a field; other objects are described by their node.
    code: str = ""

    @property
    def run(self) -> etree._Element:
        return self.node.getparent()


def read_pieces(paragraph: etree._Element) -> list[Piece]:
    return list(_pieces(paragraph, []))


def text_of(pieces: list[Piece]) -> str:
    """One character for every piece, so positions in the text are positions in the list."""
    return "".join(piece.char for piece in pieces)


def _pieces(parent: etree._Element, codes: list[str]) -> Iterator[Piece]:
    for child in parent:
        tag = child.tag
        if tag in _IGNORED or not isinstance(tag, str):
            continue
        if tag in _WRAPPERS:
            yield from _pieces(child, codes)
        elif tag == W + "t":
            for offset, char in enumerate(child.text or ""):
                yield Piece(char, child, offset)
        elif tag in (W + "tab", W + "noBreakHyphen", W + "cr"):
            yield Piece({"tab": "\t", "noBreakHyphen": "-", "cr": "\n"}[tag[len(W) :]], child)
        elif tag == W + "br":
            # A page break is layout; a line break belongs to the text.
            if child.get(W + "type", "textWrapping") == "textWrapping":
                yield Piece("\n", child)
        elif tag == W + "fldSimple":
            yield from _field(child.get(W + "instr", ""), child)
            yield from _pieces(child, codes)
        elif tag == W + "fldChar":
            if child.get(W + "fldCharType") == "begin":
                codes.append("")
            elif codes:
                # The instruction ends at the separator, or at the end when there is no result.
                yield from _field(codes[-1], child)
                codes[-1] = ""
                if child.get(W + "fldCharType") == "end":
                    codes.pop()
        elif tag == W + "instrText":
            if codes:
                codes[-1] += child.text or ""
        else:
            yield Piece(OBJECT, child)


def _field(code: str, node: etree._Element) -> Iterator[Piece]:
    words = code.split()
    if words and words[0].upper() not in _GENERATED:
        yield Piece(OBJECT, node, code=" ".join(words))


def remove_page_fields(root: etree._Element) -> bool:
    """Delete page numbers from a header or footer. Other texts stay."""
    found = False
    for paragraph in list(root.iter(W + "p")):
        nodes = [n for n in paragraph.iter(W + "fldSimple") if _PAGE_FIELD.search(_instr(n))]
        nodes += list(paragraph.iter(W + "pgNum"))
        nodes += _complex_page_fields(paragraph)
        if not nodes:
            continue
        found = True
        for node in nodes:
            if node.getparent() is not None:
                node.getparent().remove(node)
        texts = list(paragraph.iter(W + "t"))
        # Dashes around the number have no meaning without it.
        if not any(c.isalnum() for text in texts for c in text.text or ""):
            for text in texts:
                text.getparent().remove(text)
    return found


def _instr(node: etree._Element) -> str:
    return node.get(W + "instr", "")


def _complex_page_fields(paragraph: etree._Element) -> list[etree._Element]:
    """All runs of the outermost fields that contain PAGE."""
    result: list[etree._Element] = []
    current: list[etree._Element] = []
    depth, code = 0, ""
    for run in paragraph.iter(W + "r"):
        kinds = [c.get(W + "fldCharType") for c in run.iter(W + "fldChar")]
        depth += kinds.count("begin")
        if depth:
            current.append(run)
            code += "".join(i.text or "" for i in run.iter(W + "instrText"))
        depth -= kinds.count("end")
        if current and depth <= 0:
            if _PAGE_FIELD.search(code):
                result += current
            current, code, depth = [], "", 0
    return result
