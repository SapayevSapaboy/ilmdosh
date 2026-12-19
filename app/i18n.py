import json
from functools import lru_cache
from pathlib import Path

LOCALES_DIR = Path(__file__).resolve().parent.parent / "locales"
DEFAULT_LANG = "uz"


@lru_cache
def load_locale(lang: str) -> dict[str, str]:
    return json.loads((LOCALES_DIR / f"{lang}.json").read_text(encoding="utf-8"))


@lru_cache
def _labels() -> dict[str, str]:
    return json.loads((LOCALES_DIR / "admin.json").read_text(encoding="utf-8"))


def label(key: str) -> str:
    """A text of the administrator's panel, which is only in Uzbek."""
    return _labels().get(key) or load_locale(DEFAULT_LANG)[key]


def translate(key: str, lang: str | None = None) -> str:
    """Translate a key, falling back to Uzbek for an unsupported language."""
    if lang not in ("uz", "ru"):
        lang = DEFAULT_LANG
    return load_locale(lang)[key]
