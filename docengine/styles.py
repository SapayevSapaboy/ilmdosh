"""Effective formatting: defaults -> paragraph style chain -> numbering -> run style -> direct."""

from dataclasses import dataclass

from lxml import etree

from docengine.package import A, DocxPackage, W

ALIGNMENTS = {
    "both": "justify",
    "distribute": "justify",
    "left": "left",
    "start": "left",
    "right": "right",
    "end": "right",
    "center": "center",
}
TWIPS_PER_MM = 1440 / 25.4

Props = dict[str, str]


@dataclass(frozen=True)
class ParagraphFormat:
    alignment: str
    # A multiple such as 1.5, or None when the spacing is fixed in points.
    line_spacing: float | None
    line_exact_pt: float | None
    first_line_mm: float
    # None when Word computes the space automatically.
    before_pt: float | None
    after_pt: float | None
    page_break_before: bool
    outline_level: int | None


@dataclass(frozen=True)
class RunFormat:
    ascii_font: str
    other_font: str
    size_pt: float
    bold: bool
    caps: bool
    hidden: bool
    raised: bool


def is_on(value: str | None) -> bool:
    return value not in (None, "0", "false", "off")


class StyleSheet:
    def __init__(self, package: DocxPackage) -> None:
        self._theme = _theme_fonts(package.related("theme"))
        self._styles: dict[str, etree._Element] = {}
        self._default_paragraph: str | None = None
        self._p_defaults: Props = {}
        self._r_defaults: Props = {}
        root = package.related("styles")
        if root is None:
            return
        for style in root.iter(W + "style"):
            style_id = style.get(W + "styleId", "")
            self._styles[style_id] = style
            if style.get(W + "type") == "paragraph" and is_on(style.get(W + "default")):
                self._default_paragraph = style_id
        defaults = root.find(W + "docDefaults")
        if defaults is not None:
            self._p_defaults = _paragraph_props(defaults.find(f"{W}pPrDefault/{W}pPr"))
            self._r_defaults = self._run_props(defaults.find(f"{W}rPrDefault/{W}rPr"))

    def paragraph_style(self, paragraph: etree._Element) -> str | None:
        element = paragraph.find(f"{W}pPr/{W}pStyle")
        style_id = element.get(W + "val") if element is not None else None
        return style_id if style_id in self._styles else self._default_paragraph

    def style_name(self, style_id: str | None) -> str:
        style = self._styles.get(style_id or "")
        name = style.find(W + "name") if style is not None else None
        return name.get(W + "val", "") if name is not None else ""

    def style_numbering(self, style_id: str | None) -> etree._Element | None:
        """The numPr of the closest style in the chain that has one."""
        for style in reversed(self._chain(style_id)):
            num_pr = style.find(f"{W}pPr/{W}numPr")
            if num_pr is not None:
                return num_pr
        return None

    def paragraph_format(
        self, paragraph: etree._Element, numbering_pr: etree._Element | None = None
    ) -> ParagraphFormat:
        props = dict(self._p_defaults)
        for style in self._chain(self.paragraph_style(paragraph)):
            props |= _paragraph_props(style.find(W + "pPr"))
        props |= _paragraph_props(numbering_pr)
        props |= _paragraph_props(paragraph.find(W + "pPr"))

        line = _number(props.get("line"), 240)
        exact = props.get("lineRule", "auto") in ("exact", "atLeast")
        outline = int(_number(props.get("outlineLvl"), 9))
        first_line = _number(props.get("firstLine"), 0) - _number(props.get("hanging"), 0)
        return ParagraphFormat(
            alignment=ALIGNMENTS.get(props.get("jc", "left"), "left"),
            line_spacing=None if exact else line / 240,
            line_exact_pt=line / 20 if exact else None,
            first_line_mm=first_line / TWIPS_PER_MM,
            before_pt=_space(props, "before"),
            after_pt=_space(props, "after"),
            page_break_before=is_on(props.get("pageBreakBefore")),
            outline_level=outline if 0 <= outline <= 8 else None,
        )

    def run_format(self, paragraph: etree._Element, run: etree._Element) -> RunFormat:
        paragraph_props = self._style_run_props(self.paragraph_style(paragraph))
        r_pr = run.find(W + "rPr")
        style = r_pr.find(W + "rStyle") if r_pr is not None else None
        run_style = self._style_run_props(style.get(W + "val") if style is not None else None)
        direct = self._run_props(r_pr)
        props = self._r_defaults | paragraph_props | run_style | direct

        def toggle(name: str) -> bool:
            if name in direct:
                return is_on(direct[name])
            # Toggle properties set in both styles cancel each other.
            by_style = is_on(paragraph_props.get(name)) != is_on(run_style.get(name))
            return by_style or is_on(self._r_defaults.get(name))

        ascii_font = props.get("ascii", "Times New Roman")
        return RunFormat(
            ascii_font=ascii_font,
            other_font=props.get("hAnsi", ascii_font),
            size_pt=_number(props.get("sz"), 20) / 2,
            bold=toggle("b"),
            caps=toggle("caps"),
            hidden=toggle("vanish"),
            raised=props.get("vertAlign", "baseline") != "baseline",
        )

    def _chain(self, style_id: str | None) -> list[etree._Element]:
        """Styles from the base one to the given one."""
        chain: list[etree._Element] = []
        seen: set[str] = set()
        while style_id in self._styles and style_id not in seen:
            seen.add(style_id)
            style = self._styles[style_id]
            chain.append(style)
            based_on = style.find(W + "basedOn")
            style_id = based_on.get(W + "val") if based_on is not None else None
        return chain[::-1]

    def _style_run_props(self, style_id: str | None) -> Props:
        props: Props = {}
        for style in self._chain(style_id):
            props |= self._run_props(style.find(W + "rPr"))
        return props

    def _run_props(self, r_pr: etree._Element | None) -> Props:
        props: Props = {}
        if r_pr is None:
            return props
        fonts = r_pr.find(W + "rFonts")
        if fonts is not None:
            for slot in ("ascii", "hAnsi"):
                theme_font = self._theme.get(fonts.get(f"{W}{slot}Theme", ""))
                font = theme_font or fonts.get(W + slot)
                if font:
                    props[slot] = font
        for tag in ("b", "caps", "vanish", "sz", "vertAlign"):
            element = r_pr.find(W + tag)
            if element is not None:
                props[tag] = element.get(W + "val", "1")
        return props


def _paragraph_props(p_pr: etree._Element | None) -> Props:
    props: Props = {}
    if p_pr is None:
        return props
    for tag in ("spacing", "ind"):
        element = p_pr.find(W + tag)
        if element is not None:
            props |= {name.removeprefix(W): value for name, value in element.attrib.items()}
    # These two exclude each other, so the one set here cancels an inherited other one.
    if "firstLine" in props:
        props.setdefault("hanging", "0")
    elif "hanging" in props:
        props["firstLine"] = "0"
    for tag, default in (("jc", ""), ("outlineLvl", ""), ("pageBreakBefore", "1")):
        element = p_pr.find(W + tag)
        if element is not None:
            props[tag] = element.get(W + "val", default)
    return props


def _theme_fonts(theme: etree._Element | None) -> dict[str, str]:
    fonts: dict[str, str] = {}
    if theme is None:
        return fonts
    for kind in ("major", "minor"):
        latin = theme.find(f".//{A}{kind}Font/{A}latin")
        if latin is not None and latin.get("typeface"):
            fonts[f"{kind}Ascii"] = fonts[f"{kind}HAnsi"] = latin.get("typeface")
    return fonts


def _number(value: str | None, default: float) -> float:
    try:
        return float(value) if value is not None else default
    except ValueError:
        return default


def _space(props: Props, side: str) -> float | None:
    if is_on(props.get(f"{side}Autospacing")):
        return None
    return _number(props.get(side), 0) / 20
