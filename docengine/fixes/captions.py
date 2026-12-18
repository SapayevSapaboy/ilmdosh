"""Numbers of tables and figures, and the places of the text that mention them."""

import copy
import re
from dataclasses import dataclass

from lxml import etree

from docengine.content import Piece, read_pieces, text_of
from docengine.fixes.editor import XML_SPACE, Editor
from docengine.fixes.fields import field, unwrap_fields
from docengine.package import W
from docengine.rules.base import TEXT_ZONES
from docengine.rules.captions import CAPTION_ZONES, can_renumber, compact, same_word
from docengine.structure import APOSTROPHES, Caption, Role, find_caption_number
from docengine.template import Caption as CaptionFormat

_NUMBER = r"\d{1,2}(?:\.\d{1,3})*"
_AND = r"(?:,|va|hamda|yoki|ва|ҳамда|ёки|и|или|and|or|-|–|—)"
_LIST = rf"{_NUMBER}(?:[-–]?\s*{_AND}\s*[-–]?\s*{_NUMBER})*"
_LATIN_ENDING = r"(?:lar)?(?:i|ning|ni|ga|da|dan|dagi|gacha|si|larga|cha)*"
_CYRILLIC_ENDING = r"(?:лар)?(?:и|нинг|ни|га|да|дан|даги|гача|си|ча)*"
_WORDS = {
    "table": (
        rf"(?:jadval{_LATIN_ENDING}|жадвал{_CYRILLIC_ENDING}|таблиц\w{{1,3}})",
        r"(?:таблиц\w{1,3}|табл\.|table|tables)",
    ),
    "figure": (
        rf"(?:rasm{_LATIN_ENDING}|расм{_CYRILLIC_ENDING}|рисун\w{{2,4}})",
        r"(?:рисун\w{2,4}|рис\.|figure|figures|fig\.)",
    ),
}


@dataclass(frozen=True)
class Renumbering:
    """A number that was replaced, or could not be when "new" is None."""

    kind: str
    old: str
    new: str | None
    block: int
    is_reference: bool


@dataclass(frozen=True)
class _New:
    old: tuple[int, ...]
    new: tuple[int, ...]
    chapter: int | None


def renumber(editor: Editor, kind: str) -> list[Renumbering]:
    """Give every caption of the kind its number as a SEQ field and update the text."""
    context = editor.context
    expected: CaptionFormat = getattr(context.config, f"{kind}s")
    captions = [
        caption
        for caption in context.structure.captions
        if caption.kind == kind and context.structure.zones[caption.index] in CAPTION_ZONES
    ]
    if expected.numbering is None or not can_renumber(context, captions):
        return []
    counters: dict[int | None, int] = {}
    numbers: list[_New] = []
    result = []
    for caption in captions:
        chapter = context.structure.chapters[caption.index]
        if caption.continued:
            same = [n for n in numbers if n.old == caption.numbers]
            if not same:
                continue
            new = same[-1].new
        else:
            group = None
            if expected.numbering == "by_chapter":
                group = chapter or (caption.numbers[0] if len(caption.numbers) > 1 else None)
                if group is None:
                    continue
            counters[group] = counters.get(group, 0) + 1
            new = (counters[group],) if group is None else (group, counters[group])
            numbers.append(_New(caption.numbers, new, chapter))
        _write_caption(editor, caption, expected, new)
        if caption.numbers != new:
            result.append(
                Renumbering(kind, _show(caption.numbers), _show(new), caption.index, False)
            )
    return result + _update_references(editor, kind, numbers)


def _write_caption(
    editor: Editor, caption: Caption, expected: CaptionFormat, new: tuple[int, ...]
) -> None:
    paragraph = editor.blocks[caption.index]
    unwrap_fields(paragraph, {"SEQ", "STYLEREF"})
    pieces = read_pieces(paragraph)
    text = text_of(pieces)
    found = find_caption_number(text)
    if not found:
        return
    (prefix_start, prefix_end), (start, end), _ = found
    before, after = "", ""
    if expected.label:
        label = expected.label.format(chapter=new[0], index=new[-1], roman="")
        kept = text[prefix_start:start] + _show(new) + text[end:prefix_end]
        if compact(kept) != compact(label) and same_word(kept, label):
            # Another order of the same parts: "Jadval 1" becomes "1.1-jadval".
            start, end = prefix_start, prefix_end
            before, _, after = label.partition(_show(new))
    if len(new) > 1:
        before += f"{new[0]}."
    # A separate counter for each chapter starts from 1 by itself.
    name = {"table": "Jadval", "figure": "Rasm"}[caption.kind]
    code = f"SEQ {name}{f'_{new[0]}' if len(new) > 1 else ''} \\* ARABIC"
    if caption.continued:
        replace_text(pieces, start, end, f"{before}{new[-1]}{after}")
    else:
        _insert_field(pieces, start, end, before, (code, str(new[-1])), after)
    editor.journal.replace(caption.index, start, text[start:end], f"{before}{new[-1]}{after}")


def replace_text(pieces: list[Piece], start: int, end: int, new: str) -> None:
    """Replace characters; the new text takes the format of the first one."""
    first = pieces[start]
    kept = first.node.text[: first.offset] if first.node.tag == W + "t" else ""
    _delete(pieces, start, end)
    if first.node.tag != W + "t":
        raise ValueError("the replaced text must begin with a character")
    first.node.text = kept + new + first.node.text[len(kept) :]
    first.node.set(XML_SPACE, "preserve")


def _insert_field(
    pieces: list[Piece], start: int, end: int, before: str, value: tuple[str, str], after: str
) -> None:
    first = pieces[start]
    run = first.run
    replace_text(pieces, start, end, before)
    split_at = first.offset + len(before)
    rest = copy.copy(first.node)
    rest.text, first.node.text = after + first.node.text[split_at:], first.node.text[:split_at]
    tail = etree.Element(W + "r")
    properties = run.find(W + "rPr")
    if properties is not None:
        tail.append(copy.deepcopy(properties))
    following = list(first.node.itersiblings())
    if rest.text:
        tail.append(rest)
    tail.extend(following)
    new_runs = field(*value, properties)
    if len(tail) > (properties is not None):
        new_runs.append(tail)
    for element in reversed(new_runs):
        run.addnext(element)


def _delete(pieces: list[Piece], start: int, end: int) -> None:
    offsets: dict[etree._Element, set[int]] = {}
    for piece in pieces[start:end]:
        offsets.setdefault(piece.node, set()).add(piece.offset)
    for node, removed in offsets.items():
        if node.tag == W + "t":
            node.text = "".join(c for n, c in enumerate(node.text) if n not in removed)
        else:
            node.getparent().remove(node)


# Mentions in the text


def _update_references(editor: Editor, kind: str, numbers: list[_New]) -> list[Renumbering]:
    if all(n.old == n.new for n in numbers):
        return []
    context = editor.context
    result = []
    for block in context.paragraphs(TEXT_ZONES, Role.TEXT, Role.SUBHEADING, Role.NOTE):
        pieces = read_pieces(editor.blocks[block.index])
        text = text_of(pieces)
        chapter = context.structure.chapters[block.index]
        # From the end, so that earlier positions stay correct.
        for start, end in reversed(find_references(text, kind)):
            old = tuple(int(part) for part in text[start:end].split("."))
            found = {n.new for n in numbers if n.old == old}
            if len(found) > 1:
                # Numbers that began again in every chapter: the one of this chapter is meant.
                found = {n.new for n in numbers if n.old == old and n.chapter == chapter}
            if not found and not any(n.old == old for n in numbers):
                continue
            if len(found) != 1:
                result.append(Renumbering(kind, _show(old), None, block.index, True))
                continue
            new = found.pop()
            if new == old:
                continue
            replace_text(pieces, start, end, _show(new))
            editor.journal.replace(block.index, start, text[start:end], _show(new))
            result.append(Renumbering(kind, _show(old), _show(new), block.index, True))
    return sorted(result, key=lambda r: r.block)


def find_references(text: str, kind: str) -> list[tuple[int, int]]:
    """Positions of the numbers in "5-jadvalda", "1, 2-rasmlar", "2.1 jadval" or "рис. 5"."""
    text = text.translate(APOSTROPHES)
    after, before = _WORDS[kind]
    patterns = (
        # "5 jadval" without a hyphen means five tables, so there a point is required.
        rf"(?<![\w.,-])({_LIST})\s*[-–—]\s*{after}(?!\w)",
        rf"(?<![\w.,-])(\d{{1,2}}\.\d{{1,3}})\s*{after}(?!\w)",
        rf"(?<!\w){before}\s*№?\s*({_LIST})(?![\w%])",
        rf"(?<!\w){after}\s*№\s*({_LIST})(?![\w%])",
    )
    spans = set()
    for pattern in patterns:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            if text.rfind("[", 0, match.start()) > text.rfind("]", 0, match.start()):
                continue  # "[12, 3-jadval]" is a table of another work.
            offset, found = match.start(1), list(re.finditer(_NUMBER, match.group(1)))
            plural = not re.search(
                r"jadval(?!lar)|rasm(?!lar)|жадвал(?!лар)|расм(?!лар)", match[0], re.I
            )
            for number in found:
                hyphen = match.group(1)[number.end() :].lstrip()[:1] in ("-", "–", "—")
                if plural or hyphen or number is found[-1]:
                    spans.add((offset + number.start(), offset + number.end()))
    return sorted(spans)


def _show(numbers: tuple[int, ...]) -> str:
    return ".".join(map(str, numbers))
