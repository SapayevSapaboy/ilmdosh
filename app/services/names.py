"""The name of the file of a student, so that the files sent back carry it."""

import re

# Telegram shows long names cut, and a file system may refuse them.
MAX_STEM = 100
MAX_SUFFIX = 10
# Characters that a file system or a header does not accept.
_UNSAFE = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]+')


def clean_name(raw: str | None) -> str | None:
    """A name that is safe to give to a file, or None when nothing is left of it."""
    if not raw:
        return None
    # Some clients send the whole path.
    name = re.split(r"[/\\]", raw)[-1]
    stem, dot, suffix = name.rpartition(".")
    if not dot:
        stem, suffix = name, ""
    stem = " ".join(_UNSAFE.sub(" ", stem).split()).strip(" .")[:MAX_STEM].rstrip(" .")
    suffix = _UNSAFE.sub("", suffix).strip()
    if not stem:
        return None
    suffix = suffix[:MAX_SUFFIX].lower()
    return f"{stem}.{suffix}" if suffix else stem


def stem_of(name: str) -> str:
    return name.rpartition(".")[0] or name
