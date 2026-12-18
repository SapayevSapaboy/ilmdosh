from aiogram.filters.callback_data import CallbackData
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from app.i18n import translate
from app.models.enums import CheckStatus
from app.services.checks import CheckView
from app.services.universities import Named

LANGUAGES = {"uz": "O'zbekcha", "ru": "Русский"}
MENU = ("check", "plan", "works", "help")
# Telegram shows about this much of a name on a button.
MAX_BUTTON = 60


class LanguageButton(CallbackData, prefix="lang"):
    code: str


class ConsentButton(CallbackData, prefix="consent"):
    agree: bool


class UniversityButton(CallbackData, prefix="uni"):
    # 0 is the common check.
    id: int


class FacultyButton(CallbackData, prefix="faculty"):
    # The position in the list, -1 when the student's one is not in it.
    index: int


class WorkLangButton(CallbackData, prefix="worklang"):
    code: str


class RequestButton(CallbackData, prefix="request"):
    # "start" or "no_file"
    action: str


class RetryButton(CallbackData, prefix="retry"):
    check_id: int


class WorkButton(CallbackData, prefix="work"):
    # "report", "ask", "delete" or "keep"
    action: str
    check_id: int


class AnswerButton(CallbackData, prefix="answer"):
    # "useful" or "would_buy"
    question: str
    check_id: int
    yes: bool


class MenuButton(CallbackData, prefix="menu"):
    # "check" or "language"
    action: str


def _button(text: str, data: CallbackData) -> InlineKeyboardButton:
    if len(text) > MAX_BUTTON:
        text = text[: MAX_BUTTON - 1] + "…"
    return InlineKeyboardButton(text=text, callback_data=data.pack())


def _column(*buttons: InlineKeyboardButton) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[button] for button in buttons])


def _row(*buttons: InlineKeyboardButton) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(buttons)])


def menu_texts(name: str) -> set[str]:
    """The button of the main menu in every language."""
    return {translate(f"button.{name}", lang) for lang in LANGUAGES}


def main_menu(lang: str) -> ReplyKeyboardMarkup:
    check, plan, works, help_ = (
        KeyboardButton(text=translate(f"button.{name}", lang)) for name in MENU
    )
    return ReplyKeyboardMarkup(keyboard=[[check, plan], [works, help_]], resize_keyboard=True)


def languages() -> InlineKeyboardMarkup:
    return _row(*(_button(name, LanguageButton(code=code)) for code, name in LANGUAGES.items()))


def consent(lang: str) -> InlineKeyboardMarkup:
    return _column(
        _button(translate("button.agree", lang), ConsentButton(agree=True)),
        _button(translate("button.disagree", lang), ConsentButton(agree=False)),
    )


def universities(found: list[Named], lang: str) -> InlineKeyboardMarkup:
    return _column(
        *(_button(u.name, UniversityButton(id=u.id)) for u in found),
        _button(translate("button.no_university", lang), RequestButton(action="start")),
    )


def faculties(names: list[str], lang: str) -> InlineKeyboardMarkup:
    return _column(
        *(_button(name, FacultyButton(index=i)) for i, name in enumerate(names)),
        _button(translate("button.other_faculty", lang), FacultyButton(index=-1)),
    )


def work_languages(codes: list[str], lang: str) -> InlineKeyboardMarkup:
    return _column(
        *(_button(translate(f"lang.{code}", lang), WorkLangButton(code=code)) for code in codes)
    )


def no_file(lang: str) -> InlineKeyboardMarkup:
    return _column(_button(translate("button.no_file", lang), RequestButton(action="no_file")))


def common_check(lang: str) -> InlineKeyboardMarkup:
    return _column(_button(translate("button.common_check", lang), UniversityButton(id=0)))


def help_buttons(lang: str) -> InlineKeyboardMarkup:
    return _column(_button(translate("button.language", lang), MenuButton(action="language")))


def after_failure(view: CheckView) -> InlineKeyboardMarkup:
    if view.retryable:
        button = _button(translate("button.retry", view.lang), RetryButton(check_id=view.id))
    else:
        button = _button(translate("button.other_file", view.lang), MenuButton(action="check"))
    return _column(button)


def question(name: str, check_id: int, lang: str) -> InlineKeyboardMarkup:
    return _row(
        *(
            _button(
                translate(f"button.{key}", lang),
                AnswerButton(question=name, check_id=check_id, yes=key == "yes"),
            )
            for key in ("yes", "no")
        )
    )


def works(views: list[CheckView], lang: str) -> InlineKeyboardMarkup | None:
    rows = []
    for number, view in enumerate(views, 1):
        row = []
        if view.status == CheckStatus.DONE:
            text = translate("button.report", lang).format(number=number)
            row.append(_button(text, WorkButton(action="report", check_id=view.id)))
        text = translate("button.delete", lang).format(number=number)
        row.append(_button(text, WorkButton(action="ask", check_id=view.id)))
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def confirm_delete(check_id: int, lang: str) -> InlineKeyboardMarkup:
    return _row(
        _button(
            translate("button.delete_now", lang), WorkButton(action="delete", check_id=check_id)
        ),
        _button(translate("button.keep", lang), WorkButton(action="keep", check_id=check_id)),
    )
