"""Section properties (w:sectPr) and the headers and footers they refer to."""

from lxml import etree

from docengine.package import W
from docengine.styles import is_on

RELATION_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
PLACES = ("header", "footer")
KINDS = ("default", "first", "even")

# ("footer", "default") -> relationship id
References = dict[tuple[str, str], str]


def section_elements(document: etree._Element) -> list[etree._Element]:
    """Sections of the body in order, without those of text boxes and tracked changes."""
    return [element for element in document.iter(W + "sectPr") if _is_body_section(element)]


def effective_references(sections: list[etree._Element]) -> list[References]:
    """A section without its own header or footer keeps the previous one."""
    result: list[References] = []
    current: References = {}
    for section in sections:
        for place in PLACES:
            for reference in section.iterchildren(f"{W}{place}Reference"):
                kind = reference.get(W + "type", "default")
                current = current | {(place, kind): reference.get(RELATION_ID, "")}
        result.append(current)
    return result


def gutter_side(settings: etree._Element | None, section: etree._Element) -> str:
    """The side to which Word adds the gutter, the extra margin for binding."""
    if settings is not None and _flag(settings, "gutterAtTop"):
        return "top"
    return "right" if _flag(section, "rtlGutter") else "left"


def has_title_page(section: etree._Element) -> bool:
    element = section.find(W + "titlePg")
    return element is not None and is_on(element.get(W + "val", "1"))


def _flag(parent: etree._Element, tag: str) -> bool:
    element = parent.find(W + tag)
    return element is not None and is_on(element.get(W + "val", "1"))


def _is_body_section(element: etree._Element) -> bool:
    if element.getparent().tag not in (W + "body", W + "pPr"):
        return False
    return not any(a.tag in (W + "tbl", W + "txbxContent") for a in element.iterancestors())
