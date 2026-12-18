"""Recognises versions of the same work without keeping its text."""

from hashlib import blake2b

from docengine.document import Paragraph, Table, read_document
from docengine.package import DocxPackage
from docengine.structure import normalize

SHINGLE_WORDS = 3
SAMPLE_SIZE = 400


def _hashes(package: DocxPackage) -> set[int]:
    words: list[str] = []
    for block in read_document(package).blocks:
        if isinstance(block, Paragraph):
            words += normalize(block.text).split()
        elif isinstance(block, Table):
            words += normalize(" ".join(map(" ".join, block.rows))).split()
    # Numbers change when captions and headings are renumbered.
    words = ["".join(filter(str.isalpha, word)) for word in words]
    words = [word for word in words if word]
    shingles = {" ".join(words[i : i + SHINGLE_WORDS]) for i in range(len(words))}
    return {int.from_bytes(blake2b(s.encode(), digest_size=6).digest()) for s in shingles}


def fingerprint(data: bytes) -> list[int]:
    """The smallest hashes: a random but repeatable sample of the work."""
    return sorted(_hashes(DocxPackage(data)))[:SAMPLE_SIZE]


def similarity(data: bytes, known: list[int]) -> float:
    """The part of the known work that is found in the file, from 0 to 1."""
    if not known:
        return 0.0
    return len(_hashes(DocxPackage(data)) & set(known)) / len(known)
