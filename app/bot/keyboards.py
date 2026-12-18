from aiogram.filters.callback_data import CallbackData
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from app.i18n import translate
from app.models.enums import CheckStatus, FixStatus, NoticeKind
from app.services.checks import CheckView
from app.services.fixes import FixView
from app.services.notices import NoticeView
from app.services.orders import OrderView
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


class BuyButton(CallbackData, prefix="buy"):
    check_id: int


class OrderButton(CallbackData, prefix="order"):
    # "files", "upload", "ask" or "delete"
    action: str
    order_id: int


class AdminButton(CallbackData, prefix="admin"):
    # A payment: "refund", "refund_sure" or "refund_no". A fixed file: "allow" or "reject".
    action: str
    id: int


class MenuButton(CallbackData, prefix="menu"):
    # "check" or "language"
    action: str


def money(amount: int) -> str:
    return f"{amount:,}".replace(",", " ")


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


def _buy_button(check_id: int, lang: str, price: int) -> InlineKeyboardButton:
    text = translate("button.buy", lang).format(price=money(price))
    return _button(text, BuyButton(check_id=check_id))


def buy(check_id: int, lang: str, price: int) -> InlineKeyboardMarkup:
    return _column(_buy_button(check_id, lang, price))


def report(check_id: int, lang: str, price: int | None) -> InlineKeyboardMarkup:
    """The question under a report, and the offer when there is one."""
    markup = question("useful", check_id, lang)
    if price is not None:
        markup.inline_keyboard.append([_buy_button(check_id, lang, price)])
    return markup


def pay(links: dict[str, str], lang: str) -> InlineKeyboardMarkup:
    text = translate("button.pay", lang)
    return _column(
        *(
            InlineKeyboardButton(text=text.format(provider=title), url=url)
            for title, url in links.items()
        )
    )


def _order_button(name: str, action: str, order_id: int, lang: str) -> InlineKeyboardButton:
    text = translate(f"button.{name}", lang).format(number=order_id)
    return _button(text, OrderButton(action=action, order_id=order_id))


def after_fix(view: FixView) -> InlineKeyboardMarkup | None:
    finished = view.status in (FixStatus.DONE, FixStatus.FAILED)
    if not finished or not view.order.has_uploads or (view.is_first and view.error):
        return None
    return _column(_order_button("new_version", "upload", view.order.id, view.lang))


def orders(views: list[OrderView], with_files: set[int], lang: str) -> InlineKeyboardMarkup | None:
    rows = []
    for view in views:
        if view.id in with_files:
            rows.append(
                [
                    _order_button("fixed_file", "files", view.id, lang),
                    _order_button("delete_files", "ask", view.id, lang),
                ]
            )
        if view.accepts_files:
            rows.append([_order_button("new_version", "upload", view.id, lang)])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def confirm_delete_files(order_id: int, lang: str) -> InlineKeyboardMarkup:
    return _row(
        _order_button("delete_now", "delete", order_id, lang),
        _button(translate("button.keep", lang), WorkButton(action="keep", check_id=0)),
    )


def _admin(*actions: str, item_id: int, lang: str) -> InlineKeyboardMarkup:
    return _column(
        *(
            _button(
                translate(f"button.admin_{action}", lang), AdminButton(action=action, id=item_id)
            )
            for action in actions
        )
    )


def refund(payment_id: int, lang: str, sure: bool = False) -> InlineKeyboardMarkup:
    actions = ("refund_sure", "refund_no") if sure else ("refund",)
    return _admin(*actions, item_id=payment_id, lang=lang)


def notice(view: NoticeView, lang: str) -> InlineKeyboardMarkup | None:
    if view.kind == NoticeKind.ADMIN_REFUND:
        return refund(view.payment_id, lang)
    if view.kind == NoticeKind.ADMIN_REVIEW:
        return _admin("allow", "reject", item_id=view.fix_id, lang=lang)
    return None


def works(views: list[CheckView], fixable: set[int], lang: str) -> InlineKeyboardMarkup | None:
    rows = []
    for number, view in enumerate(views, 1):
        row = []
        if view.status == CheckStatus.DONE:
            text = translate("button.report", lang).format(number=number)
            row.append(_button(text, WorkButton(action="report", check_id=view.id)))
        text = translate("button.delete", lang).format(number=number)
        row.append(_button(text, WorkButton(action="ask", check_id=view.id)))
        rows.append(row)
        if view.id in fixable:
            text = translate("button.fix_work", lang).format(number=number)
            rows.append([_button(text, BuyButton(check_id=view.id))])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def confirm_delete(check_id: int, lang: str) -> InlineKeyboardMarkup:
    return _row(
        _button(
            translate("button.delete_now", lang), WorkButton(action="delete", check_id=check_id)
        ),
        _button(translate("button.keep", lang), WorkButton(action="keep", check_id=check_id)),
    )
