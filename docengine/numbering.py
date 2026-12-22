"""Automatic list numbers, which Word shows but does not store in the text."""

import re

from lxml import etree

from docengine.package import W


class Numbering:
    def __init__(self, root: etree._Element | None) -> None:
        self._levels: dict[str, dict[int, etree._Element]] = {}
        self._abstract: dict[str, str] = {}
        self._starts: dict[str, dict[int, int]] = {}
        self._counters: dict[str, dict[int, int]] = {}
        self._seen: set[str] = set()
        if root is None:
            return
        abstract_levels = {
            abstract.get(W + "abstractNumId", ""): {
                int(level.get(W + "ilvl", "0")): level for level in abstract.iterchildren(W + "lvl")
            }
            for abstract in root.iterchildren(W + "abstractNum")
        }
        for num in root.iterchildren(W + "num"):
            num_id = num.get(W + "numId", "")
            abstract_id = _value(num, "abstractNumId", "")
            self._abstract[num_id] = abstract_id
            self._levels[num_id] = dict(abstract_levels.get(abstract_id, {}))
            for override in num.iterchildren(W + "lvlOverride"):
                level = int(override.get(W + "ilvl", "0"))
                start = override.find(W + "startOverride")
                if start is not None:
                    value = int(start.get(W + "val", "1"))
                    self._starts.setdefault(num_id, {})[level] = value
                replacement = override.find(W + "lvl")
                if replacement is not None:
                    self._levels[num_id][level] = replacement

    def list_of(self, num_pr: etree._Element | None) -> str | None:
        """The list whose numbers the paragraph continues: the abstract definition."""
        if num_pr is None:
            return None
        return self._abstract.get(_value(num_pr, "numId", "0"))

    def next(self, num_pr: etree._Element | None) -> tuple[str, etree._Element | None]:
        """The label of the next paragraph and the indents its level defines."""
        if num_pr is None:
            return "", None
        num_id = _value(num_pr, "numId", "0")
        level = int(_value(num_pr, "ilvl", "0"))
        levels = self._levels.get(num_id, {})
        if level not in levels:
            return "", None

        # Lists that share an abstract definition continue each other's numbers.
        counters = self._counters.setdefault(self._abstract[num_id], {})
        if num_id not in self._seen:
            self._seen.add(num_id)
            for overridden, start in self._starts.get(num_id, {}).items():
                counters[overridden] = start - 1
        first = int(_value(levels[level], "start", "1"))
        counters[level] = counters.get(level, first - 1) + 1
        for deeper in [key for key in counters if key > level]:
            del counters[deeper]

        properties = levels[level].find(W + "pPr")
        if _value(levels[level], "numFmt", "decimal") in ("bullet", "none"):
            return "", properties

        def number(match: re.Match[str]) -> str:
            position = int(match.group(1)) - 1
            if position not in levels:
                return ""
            value = counters.get(position, int(_value(levels[position], "start", "1")))
            return _format_number(value, _value(levels[position], "numFmt", "decimal"))

        label = re.sub(r"%(\d)", number, _value(levels[level], "lvlText", ""))
        return label.strip(), properties


def to_roman(number: int) -> str:
    values = (100, 90, 50, 40, 10, 9, 5, 4, 1)
    digits = ("C", "XC", "L", "XL", "X", "IX", "V", "IV", "I")
    result = ""
    for value, digit in zip(values, digits, strict=True):
        while number >= value:
            result += digit
            number -= value
    return result


def from_roman(text: str) -> int | None:
    """Parse a canonical Roman number up to 100."""
    return next((n for n in range(1, 101) if to_roman(n) == text.upper()), None)


def _format_number(value: int, kind: str) -> str:
    if kind == "upperRoman":
        return to_roman(value)
    if kind == "lowerRoman":
        return to_roman(value).lower()
    if kind in ("upperLetter", "lowerLetter") and 1 <= value <= 26:
        return chr((65 if kind == "upperLetter" else 97) + value - 1)
    return str(value)


def _value(parent: etree._Element, tag: str, default: str) -> str:
    element = parent.find(W + tag)
    return element.get(W + "val", default) if element is not None else default
