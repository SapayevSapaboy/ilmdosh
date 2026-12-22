import json
import os
import time

from app.bot.file_names import changes_name, fixed_name, report_name
from app.bot.heartbeat import MAX_AGE_SECONDS, is_alive
from app.i18n import LOCALES_DIR, translate
from app.services.names import MAX_STEM, clean_name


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
    assert translate("bot.menu", "de") == translate("bot.menu", "uz")
    assert translate("bot.menu", "ru") != translate("bot.menu", "uz")


def test_name_of_the_file_is_kept_safely():
    assert clean_name("Aliyev dissertatsiya.DOCX") == "Aliyev dissertatsiya.docx"
    assert clean_name("Диссертация  Каримов.doc") == "Диссертация Каримов.doc"
    # A path, characters that a file system refuses and nothing but an extension.
    assert clean_name("C:\\Users\\a\\ish.doc") == "ish.doc"
    assert clean_name("../../x/y.docx") == "y.docx"
    assert clean_name('a:b*?"\x00.docx') == "a b.docx"
    assert clean_name("ish v2.final.docx") == "ish v2.final.docx"
    for empty in (None, "", ".docx", "  ..docx"):
        assert clean_name(empty) is None
    long = clean_name("x" * 300 + ".docx")
    assert long == "x" * MAX_STEM + ".docx"


def test_files_sent_back_repeat_the_name():
    assert fixed_name("Ish {0}.doc", "uz") == "Ish {0}.docx"
    assert report_name("Ish {0}.doc", "uz") == "Ish {0} - hisobot.pdf"
    assert changes_name("Ish.docx", "ru") == "Ish - izmeneniya.docx"
    # Works that were sent before the name was kept.
    assert report_name(None, "uz") == translate("bot.report_file", "uz")
    assert fixed_name(None, "ru") == translate("bot.fixed_file", "ru")
