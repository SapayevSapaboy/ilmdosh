import json
import os
import time

from app.bot.heartbeat import MAX_AGE_SECONDS, is_alive
from app.i18n import LOCALES_DIR, translate


def test_heartbeat_freshness(tmp_path):
    path = tmp_path / "beat"
    assert not is_alive(path)
    path.touch()
    assert is_alive(path)
    old = time.time() - MAX_AGE_SECONDS - 1
    os.utime(path, (old, old))
    assert not is_alive(path)


def test_locales_have_the_same_keys():
    uz, ru = (
        json.loads((LOCALES_DIR / f"{lang}.json").read_text(encoding="utf-8"))
        for lang in ("uz", "ru")
    )
    assert uz.keys() == ru.keys()


def test_unknown_language_falls_back_to_uzbek():
    assert translate("start.not_ready", "de") == translate("start.not_ready", "uz")
    assert translate("start.not_ready", "ru") != translate("start.not_ready", "uz")
