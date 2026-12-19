"""Search of a university by name: Latin or Cyrillic letters, typing mistakes, initials."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher

from docengine.structure import normalize

MAX_RESULTS = 6
MIN_SCORE = 0.7
MIN_WORD_SCORE = 0.65
GENERIC_WEIGHT = 0.15

_CYRILLIC = str.maketrans(
    {
        **dict(zip("абвгдезийклмнопрстуфхыэ", "abvgdeziyklmnoprstufxie", strict=True)),
        "ъ": "",
        "ь": "",
        "ё": "yo",
        "ж": "j",
        "ц": "s",
        "ч": "ch",
        "ш": "sh",
        "щ": "sh",
        "ю": "yu",
        "я": "ya",
        "ў": "o",
        "қ": "q",
        "ғ": "g",
        "ҳ": "x",
    }
)


@dataclass(frozen=True)
class Named:
    id: int
    name: str


def words(text: str) -> list[str]:
    """Words in one spelling, whatever alphabet they are written in."""
    text = normalize(text).translate(_CYRILLIC).replace("'", "")
    # Many people confuse h and x, so they are one letter here. "sh" and "ch" stay.
    text = re.sub(r"(?<![sc])h", "x", text)
    return re.findall(r"[^\W_]+", text)


# Words that most names share say little about the one that is meant.
GENERIC = set(
    words(
        "universiteti universitet instituti institut akademiyasi akademiya "
        "davlat milliy nomidagi filiali shahri shahridagi"
    )
)


_TYPES = ("universitet", "institut", "akademiya")


def search(query: str, universities: Iterable[Named]) -> list[Named]:
    """The closest names, the best first."""
    asked = words(query)
    if len("".join(asked)) < 2:
        return []
    scored = [(_score(asked, words(u.name)), u) for u in universities]
    found = sorted((s for s in scored if s[0] >= MIN_SCORE), key=lambda s: (-s[0], s[1].name))
    return [university for _, university in found[:MAX_RESULTS]]


def _score(asked: list[str], name: list[str]) -> float:
    if not name:
        return 0.0
    if len(asked) == 1 and "".join(word[0] for word in name) == asked[0]:
        return 1.0
    total = weights = 0.0
    for word in asked:
        weight = GENERIC_WEIGHT if word in GENERIC else 1.0
        best = max(_similarity(word, other) for other in name)
        if _shortens(word, name):
            best = 1.0
        total += weight * (best if best >= MIN_WORD_SCORE else 0.0)
        weights += weight
    return total / weights


def _shortens(word: str, name: list[str]) -> bool:
    """TATU, O'zMU, SamDU, ToshDO'TAU: letters of the words in a row, up to the kind of the place.

    The first word may give up to four letters, the others give one. "va" is often left out.
    """
    return len(word) >= 3 and any(
        word.startswith(first[:size]) and _initials(word[size:], name[start + 1 :])
        for start, first in enumerate(name)
        for size in range(1, min(len(first), 4) + 1)
    )


def _initials(letters: str, rest: list[str]) -> bool:
    if not letters or not rest:
        return False
    word, *others = rest
    if word == "va" and _initials(letters, others):
        return True
    for size in (1, 2) if word[:2] in ("sh", "ch") else (1,):
        if letters.startswith(word[:size]):
            if letters == word[:size] and word.startswith(_TYPES):
                return True
            if _initials(letters[size:], others):
                return True
    return False


def _similarity(word: str, other: str) -> float:
    if len(word) >= 3 and other.startswith(word):
        return 1.0
    # A mistake in the beginning of a long word that is not typed to the end.
    part = other[: len(word)] if len(word) >= 5 else other
    return max(SequenceMatcher(None, word, o, autojunk=False).ratio() for o in (part, other))
