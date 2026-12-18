"""Word fields: values that Word calculates itself."""

import copy

from lxml import etree

from docengine.fixes.editor import XML_SPACE
from docengine.package import W


def text_run(text: str, properties: etree._Element | None = None) -> etree._Element:
    run = _run(properties)
    for number, part in enumerate(text.split("\t")):
        if number:
            etree.SubElement(run, W + "tab")
        if part:
            element = etree.SubElement(run, W + "t", {XML_SPACE: "preserve"})
            element.text = part
    return run


def field_start(code: str, properties: etree._Element | None = None) -> list[etree._Element]:
    """The runs before the shown value."""
    instruction = _run(properties)
    element = etree.SubElement(instruction, W + "instrText", {XML_SPACE: "preserve"})
    element.text = f" {code} "
    return [_mark("begin", properties), instruction, _mark("separate", properties)]


def field_end(properties: etree._Element | None = None) -> etree._Element:
    return _mark("end", properties)


def field(code: str, value: str, properties: etree._Element | None = None) -> list[etree._Element]:
    return [*field_start(code, properties), text_run(value, properties), field_end(properties)]


def unwrap_fields(paragraph: etree._Element, names: set[str]) -> None:
    """Turn the given fields into plain text with the value they show."""
    for node in list(paragraph.iter(W + "fldSimple")):
        if _name(node.get(W + "instr", "")) in names:
            for element in list(node):
                node.addprevious(element)
            node.getparent().remove(node)
    stack: list[tuple[list[etree._Element], list[str]]] = []
    for node in list(paragraph.iter(W + "fldChar", W + "instrText")):
        if node.tag == W + "instrText":
            if stack:
                stack[-1][0].append(node)
                stack[-1][1].append(node.text or "")
            continue
        if node.get(W + "fldCharType") == "begin":
            stack.append(([], []))
        if not stack:
            continue
        stack[-1][0].append(node)
        if node.get(W + "fldCharType") == "end":
            nodes, code = stack.pop()
            if _name("".join(code)) in names:
                for item in nodes:
                    item.getparent().remove(item)


def _name(code: str) -> str:
    return (code.split() or [""])[0].upper()


def _run(properties: etree._Element | None) -> etree._Element:
    run = etree.Element(W + "r")
    if properties is not None:
        run.append(copy.deepcopy(properties))
    return run


def _mark(kind: str, properties: etree._Element | None) -> etree._Element:
    run = _run(properties)
    etree.SubElement(run, W + "fldChar", {W + "fldCharType": kind})
    return run
