"""A copy of the document being changed. Formatting goes into new Word styles, not into runs."""

import posixpath
from typing import Any

from lxml import etree

from docengine.checker import Context
from docengine.content import read_pieces
from docengine.document import body_blocks, inline_content
from docengine.integrity import NEW_PART, Journal
from docengine.package import DocxPackage, W, parse_xml
from docengine.structure import MONOSPACE, SYMBOL_FONTS
from docengine.styles import TWIPS_PER_MM, StyleSheet

XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_RELATIONSHIP = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
_RELATIONS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.{}+xml"

# The order Word requires inside w:pPr and w:rPr.
_P_ORDER = (
    "pStyle keepNext keepLines pageBreakBefore framePr widowControl numPr suppressLineNumbers pBdr "
    "shd tabs suppressAutoHyphens kinsoku wordWrap overflowPunct topLinePunct autoSpaceDE "
    "autoSpaceDN bidi adjustRightInd snapToGrid spacing ind contextualSpacing mirrorIndents "
    "suppressOverlap jc textDirection textAlignment textboxTightWrap outlineLvl divId cnfStyle "
    "rPr sectPr pPrChange"
).split()
_R_ORDER = (
    "rStyle rFonts b bCs i iCs caps smallCaps strike dstrike outline shadow emboss imprint noProof "
    "snapToGrid vanish webHidden color spacing w kern position sz szCs highlight u effect bdr shd "
    "fitText vertAlign"
).split()
_SETTINGS_AFTER_UPDATE = (
    "hdrShapeDefaults footnotePr endnotePr compat docVars rsids mathPr attachedSchema "
    "themeFontLang clrSchemeMapping doNotIncludeSubdocsInStats doNotAutoCompressPictures "
    "forceUpgrade captions readModeInkLockDown smartTagType schemaLibrary shapeDefaults "
    "doNotEmbedSmartTags decimalSymbol listSeparator"
).split()

# Direct formatting that would hide the value of the style.
_P_DIRECT: dict[str, tuple[str, tuple[str, ...]]] = {
    "line_spacing": ("spacing", ("line", "lineRule")),
    "before_pt": ("spacing", ("before", "beforeLines", "beforeAutospacing")),
    "after_pt": ("spacing", ("after", "afterLines", "afterAutospacing")),
    "first_line_mm": ("ind", ("firstLine", "firstLineChars", "hanging", "hangingChars")),
    "alignment": ("jc", ()),
    "page_break": ("pageBreakBefore", ()),
    "outline": ("outlineLvl", ()),
}
_R_DIRECT = {"bold": ("b", "bCs"), "caps": ("caps", "smallCaps"), "size_pt": ("sz", "szCs")}
_RUN_KEYS = ("font", "size_pt", "bold", "caps")
_FONT_SLOTS = ("ascii", "hAnsi", "cs", "asciiTheme", "hAnsiTheme", "cstheme")
_STYLE_PROPS = {"font": ("ascii", "hAnsi"), "size_pt": ("sz",), "bold": ("b",), "caps": ("caps",)}

Format = dict[str, Any]


class Editor:
    def __init__(self, package: DocxPackage, context: Context) -> None:
        self.package = package
        self.context = context
        self.journal = Journal()
        self.document = package.document
        self.sheet = StyleSheet(package)
        # Elements of context.document.blocks. Indexes always refer to the original file.
        self.blocks = list(body_blocks(self.document))
        self.footnotes = package.related("footnotes")
        self._styles = package.related("styles")
        if self._styles is None:
            self._styles = etree.Element(W + "styles", nsmap={"w": W[1:-1]})
        self._derived: dict[tuple, str] = {}
        self._formats: dict[int, tuple[str, Format]] = {}
        self._parts: dict[str, bytes] = {}
        self._relations = parse_xml(package.read(self._relations_name))
        self._types = package.xml("[Content_Types].xml")
        self._update_fields = False

    # Formatting

    def set_format(self, index: int, name: str, **values: Any) -> None:
        """Collect the new format of a block. The name is the purpose of the style."""
        _, collected = self._formats.setdefault(index, (name, {}))
        collected.update(values)

    def apply_formats(self) -> None:
        for index, (name, values) in self._formats.items():
            self.format_paragraph(self.blocks[index], name, values)
            if "bold" in values:
                self.journal.bold.add(index)

    def format_paragraph(self, paragraph: etree._Element, name: str, values: Format) -> None:
        base = self.sheet.paragraph_style(paragraph)
        properties = child(paragraph, "pPr")
        put(properties, "pStyle", val=self.derive("paragraph", base, name, values))
        for key in values.keys() & _P_DIRECT.keys():
            _remove_direct(properties, *_P_DIRECT[key])
        if values.keys() & {"before_pt", "after_pt"}:
            _remove_direct(properties, "contextualSpacing", ())
        run_values = {key: values[key] for key in _RUN_KEYS if key in values}
        if not run_values:
            return
        mark = properties.find(W + "rPr")
        if mark is not None:
            _remove_run_format(mark, run_values)
        for run in inline_content(paragraph):
            if run.tag == W + "r" and run.find(W + "rPr") is not None:
                self._format_run(run.find(W + "rPr"), run_values)

    def _format_run(self, properties: etree._Element, values: Format) -> None:
        fonts = properties.find(W + "rFonts")
        font = (fonts.get(W + "ascii") or "").casefold() if fonts is not None else ""
        if font in MONOSPACE | SYMBOL_FONTS:
            values = {key: value for key, value in values.items() if key != "font"}
        _remove_run_format(properties, values)
        reference = properties.find(W + "rStyle")
        if reference is None:
            return
        own = self.sheet.style_run_props(reference.get(W + "val"))
        if own.get("ascii", "").casefold() in MONOSPACE | SYMBOL_FONTS:
            values = {key: value for key, value in values.items() if key != "font"}
        hidden = {
            # Bold in both styles would cancel itself, so the paragraph style decides alone.
            key: False if key in ("bold", "caps") else value
            for key, value in values.items()
            if any(name in own for name in _STYLE_PROPS[key])
        }
        if hidden:
            style_id = self.derive("character", reference.get(W + "val"), "Characters", hidden)
            reference.set(W + "val", style_id)

    def derive(self, kind: str, base: str | None, name: str, values: Format) -> str:
        """A style based on the one the author used, with the given values replaced."""
        key = (kind, base, name, tuple(sorted(values.items())))
        if key not in self._derived:
            self._derived[key] = self._add_style(kind, base, name, values)
        return self._derived[key]

    def _add_style(self, kind: str, base: str | None, name: str, values: Format) -> str:
        ids = {style.get(W + "styleId") for style in self._styles.iter(W + "style")}
        names = {n.get(W + "val", "").casefold() for n in self._styles.iter(W + "name")}
        number = next(n for n in range(1, 10_000) if f"Ilmdosh{n}" not in ids)
        full_name = f"Ilmdosh {name}"
        titles = (full_name, *(f"{full_name} ({n})" for n in range(2, 10_000)))
        style = etree.SubElement(
            self._styles,
            W + "style",
            {W + "type": kind, W + "customStyle": "1", W + "styleId": f"Ilmdosh{number}"},
        )
        title = next(title for title in titles if title.casefold() not in names)
        etree.SubElement(style, W + "name", {W + "val": title})
        if base:
            etree.SubElement(style, W + "basedOn", {W + "val": base})
        etree.SubElement(style, W + "qFormat")
        if kind == "paragraph" and values.keys() & _P_DIRECT.keys():
            write_paragraph_format(etree.SubElement(style, W + "pPr"), values)
        if any(key in values for key in _RUN_KEYS):
            _write_run_format(etree.SubElement(style, W + "rPr"), values)
        return f"Ilmdosh{number}"

    def find_style(self, name: str) -> str | None:
        for style in self._styles.iter(W + "style"):
            found = style.find(W + "name")
            if found is not None and found.get(W + "val", "").casefold() == name:
                return style.get(W + "styleId")
        return None

    def add_contents_style(self, level: int, values: Format) -> str:
        """The built-in style "toc N", which Word itself uses when it updates the contents."""
        if existing := self.find_style(f"toc {level}"):
            return existing
        ids = {style.get(W + "styleId") for style in self._styles.iter(W + "style")}
        style_id = next(i for i in (f"TOC{level}", f"IlmdoshTOC{level}") if i not in ids)
        style = etree.SubElement(
            self._styles, W + "style", {W + "type": "paragraph", W + "styleId": style_id}
        )
        etree.SubElement(style, W + "name", {W + "val": f"toc {level}"})
        if self.sheet.default_paragraph:
            etree.SubElement(style, W + "basedOn", {W + "val": self.sheet.default_paragraph})
        etree.SubElement(style, W + "uiPriority", {W + "val": "39"})
        properties = etree.SubElement(style, W + "pPr")
        write_paragraph_format(properties, values)
        put(properties, "ind", left=str(220 * (level - 1)), firstLine="0")
        if any(key in values for key in _RUN_KEYS):
            _write_run_format(etree.SubElement(style, W + "rPr"), values)
        return style_id

    # Parts

    @property
    def _relations_name(self) -> str:
        folder, base = posixpath.split(self.package.document_name)
        return posixpath.join(folder, "_rels", f"{base}.rels")

    def add_furniture(self, place: str, root: etree._Element, source: str | None) -> str:
        """Add a header or footer. The source is the part whose pictures it keeps."""
        folder = posixpath.dirname(self.package.document_name)
        taken = {*self.package.names(), *self._parts}
        name = next(
            path
            for n in range(1, 10_000)
            if (path := posixpath.join(folder, f"{NEW_PART}{n}.xml")) not in taken
        )
        self._parts[name] = serialize(root)
        if source:
            source_folder, base = posixpath.split(source)
            old = posixpath.join(source_folder, "_rels", f"{base}.rels")
            if old in self.package.names():
                new = posixpath.join(folder, "_rels", f"{posixpath.basename(name)}.rels")
                self._parts[new] = self.package.read(old)
        return self._register(place, name)

    def _register(self, kind: str, name: str) -> str:
        etree.SubElement(
            self._types,
            _TYPES + "Override",
            PartName=f"/{name}",
            ContentType=_CONTENT_TYPE.format(kind),
        )
        ids = {relation.get("Id") for relation in self._relations}
        relation_id = next(i for n in range(1, 10_000) if (i := f"rIdIlmdosh{n}") not in ids)
        etree.SubElement(
            self._relations,
            _RELATIONS + "Relationship",
            Id=relation_id,
            Type=_RELATIONSHIP + kind,
            Target=f"/{name}",
        )
        return relation_id

    def update_fields_on_open(self) -> None:
        self._update_fields = True

    def build(self) -> bytes:
        for mark in list(self.document.iter(W + "lastRenderedPageBreak")):
            # Word remembers the pages of the old layout here.
            mark.getparent().remove(mark)
        package = self.package
        parts = dict(self._parts)
        styles_name = package.related_name("styles")
        if styles_name is None:
            folder = posixpath.dirname(package.document_name)
            styles_name = posixpath.join(folder, f"{NEW_PART}-styles.xml")
            self._register("styles", styles_name)
        parts[styles_name] = serialize(self._styles)
        if self.footnotes is not None:
            parts[package.related_name("footnotes")] = serialize(self.footnotes)
        settings_name = package.related_name("settings")
        if self._update_fields and settings_name:
            settings = package.xml(settings_name)
            put(settings, "updateFields", _SETTINGS_AFTER_UPDATE, val="true")
            parts[settings_name] = serialize(settings)
        parts[package.document_name] = serialize(self.document)
        parts[self._relations_name] = serialize(self._relations)
        parts["[Content_Types].xml"] = serialize(self._types)
        return package.rebuild(parts)

    # Empty lines

    def remove_empty_before(self, element: etree._Element) -> None:
        """Delete empty lines and page breaks that only moved the element to a new page."""
        previous = element.getprevious()
        while previous is not None and previous.tag == W + "p":
            pieces = read_pieces(previous)
            breaks = [b for b in previous.iter(W + "br") if b.get(W + "type") == "page"]
            if any(not piece.char.isspace() for piece in pieces):
                last = pieces[-1].node
                order = {node: position for position, node in enumerate(previous.iter())}
                for item in breaks:
                    if order[item] > order[last]:
                        item.getparent().remove(item)
                return
            kept = any(next(previous.iter(W + tag), None) is not None for tag in _KEPT_MARKS)
            if kept or self._label(previous):
                for item in breaks:
                    item.getparent().remove(item)
                return
            empty, previous = previous, previous.getprevious()
            empty.getparent().remove(empty)

    def _label(self, element: etree._Element) -> str:
        index = next((i for i, block in enumerate(self.blocks) if block is element), None)
        block = self.context.document.blocks[index] if index is not None else None
        return getattr(block, "label", "")


_KEPT_MARKS = ("sectPr", "bookmarkStart", "bookmarkEnd", "commentRangeStart", "commentRangeEnd")


def serialize(root: etree._Element) -> bytes:
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def child(parent: etree._Element, tag: str) -> etree._Element:
    """The first child with the tag, created as the first one when it is missing."""
    found = parent.find(W + tag)
    if found is None:
        found = etree.Element(W + tag)
        parent.insert(0, found)
    return found


def put(
    parent: etree._Element, tag: str, following: list[str] | None = None, **values: str
) -> etree._Element:
    """Set attributes of a child, creating it in the place the schema requires."""
    found = parent.find(W + tag)
    if found is None:
        if following is None:
            order = _P_ORDER if tag in _P_ORDER else _R_ORDER
            following = order[order.index(tag) + 1 :]
        found = etree.Element(W + tag)
        tags = {W + name for name in following}
        place = next((n for n, c in enumerate(parent) if c.tag in tags), len(parent))
        parent.insert(place, found)
    for name, value in values.items():
        found.set(W + name, value)
    return found


def twips(mm: float) -> str:
    return str(round(mm * TWIPS_PER_MM))


def write_paragraph_format(properties: etree._Element, values: Format) -> None:
    if "page_break" in values:
        put(properties, "pageBreakBefore", val="1" if values["page_break"] else "0")
    if "line_spacing" in values:
        put(properties, "spacing", line=str(round(values["line_spacing"] * 240)), lineRule="auto")
    for side in ("before", "after"):
        if f"{side}_pt" in values:
            size = {side: str(round(values[f"{side}_pt"] * 20)), f"{side}Autospacing": "0"}
            put(properties, "spacing", **{f"{side}Lines": "0"}, **size)
            put(properties, "contextualSpacing", val="0")
    if "first_line_mm" in values:
        put(properties, "ind", firstLineChars="0", firstLine=twips(values["first_line_mm"]))
    if "alignment" in values:
        justify = values["alignment"] == "justify"
        put(properties, "jc", val="both" if justify else values["alignment"])
    if "outline" in values:
        put(properties, "outlineLvl", val=str(values["outline"]))


def _write_run_format(properties: etree._Element, values: Format) -> None:
    if "font" in values:
        fonts = dict.fromkeys(("ascii", "hAnsi", "cs"), values["font"])
        etree.SubElement(properties, W + "rFonts", {W + k: v for k, v in fonts.items()})
    for key, tags in (("bold", ("b", "bCs")), ("caps", ("caps",))):
        if key in values:
            for tag in tags:
                put(properties, tag, val="1" if values[key] else "0")
    if values.get("caps"):
        put(properties, "smallCaps", val="0")
    if "size_pt" in values:
        for tag in ("sz", "szCs"):
            put(properties, tag, val=str(round(values["size_pt"] * 2)))


def _remove_direct(properties: etree._Element, tag: str, attributes: tuple[str, ...]) -> None:
    element = properties.find(W + tag)
    if element is None:
        return
    for name in attributes:
        element.attrib.pop(W + name, None)
    if not attributes or not element.attrib:
        properties.remove(element)


def _remove_run_format(properties: etree._Element, values: Format) -> None:
    for key in values.keys() & _R_DIRECT.keys():
        for tag in _R_DIRECT[key]:
            for element in properties.findall(W + tag):
                properties.remove(element)
    fonts = properties.find(W + "rFonts")
    if "font" in values and fonts is not None:
        for slot in _FONT_SLOTS:
            fonts.attrib.pop(W + slot, None)
        if not fonts.attrib:
            properties.remove(fonts)
