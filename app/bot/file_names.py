"""Names of the files that the student gets back: they repeat the name of the sent file."""

from app.i18n import translate
from app.services.names import stem_of


def report_name(file_name: str | None, lang: str) -> str:
    if file_name is None:
        return translate("bot.report_file", lang)
    return translate("bot.report_named", lang).format(name=stem_of(file_name))


def fixed_name(file_name: str | None, lang: str) -> str:
    """A DOC file comes back as DOCX."""
    if file_name is None:
        return translate("bot.fixed_file", lang)
    return f"{stem_of(file_name)}.docx"


def changes_name(file_name: str | None, lang: str) -> str:
    if file_name is None:
        return translate("bot.changes_file", lang)
    return translate("bot.changes_named", lang).format(name=stem_of(file_name))
