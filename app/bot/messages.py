"""Longer messages of the bot. Plain text only, so names need no escaping."""

from collections import Counter
from datetime import datetime

from app.bot.keyboards import money
from app.i18n import translate
from app.models.enums import CheckStatus, FixStatus, OrderStatus
from app.services.access import ACCESS_TIME
from app.services.checks import KEEP_DAYS, CheckView
from app.services.fixes import FixView
from app.services.limits import TASHKENT
from app.services.notices import NoticeView
from app.services.orders import OrderView, fixable
from app.services.reports import TemplateSource, describe, describe_place
from app.tariffs import Tariff
from docengine.checker import INCOMPLETE_KEYS
from docengine.issues import Issue, Severity

# Telegram allows 4096.
MAX_LENGTH = 4000
ISSUES_SHOWN = 10
INCOMPLETE_SHOWN = 8


def source_lines(source: TemplateSource, lang: str) -> list[str]:
    """Which requirements are used, and how far they can be trusted."""
    date = source.date.strftime("%d.%m.%Y") if source.date else None
    details = {
        "report.university": source.university,
        "report.source": source.name,
        "report.source_date": date or translate("report.source_date_unknown", lang),
    }
    lines = [translate("bot.source_common", lang)] if source.common else []
    lines += [f"{translate(key, lang)}: {value}" for key, value in details.items() if value]
    if not source.approved:
        lines.append("⚠️ " + translate("report.note_draft", lang))
    return lines


def status_text(view: CheckView) -> str:
    """The text of the progress message."""
    if view.status == CheckStatus.DONE:
        return summary(view)
    if view.status == CheckStatus.FAILED:
        text = translate(f"error.{view.error}", view.lang)
        advice = "bot.failed_retry" if view.retryable else "bot.failed_other_file"
        if view.doubtful:
            advice = "bot.failed_not_a_thesis"
        return f"❌ {text}\n\n{translate(advice, view.lang)}"
    return translate(f"bot.status_{view.status.value}", view.lang)


def summary(view: CheckView) -> str:
    def text(key: str, **params) -> str:
        return translate(f"bot.{key}", view.lang).format(**params)

    issues = [issue for issue in view.issues if issue.severity != Severity.INFO]
    incomplete = [issue for issue in issues if issue.message_key in INCOMPLETE_KEYS]
    others = [issue for issue in issues if issue.message_key not in INCOMPLETE_KEYS]

    blocks = [[text("status_done")], source_lines(view.source, view.lang)]
    if view.converted:
        blocks.append(["⚠️ " + translate("report.note_converted", view.lang)])
    if not issues:
        blocks.append([text("no_issues")])
    else:
        counts = Counter(issue.type for issue in issues)
        lines = [translate("report.issues", view.lang).format(count=len(issues))]
        lines += [f"• {translate(f'type.{t}', view.lang)}: {n}" for t, n in counts.most_common()]
        blocks.append(lines)
    if incomplete:
        lines = ["⚠️ " + translate("report.incomplete", view.lang)]
        lines += [f"• {_line(issue, view.lang)}" for issue in incomplete[:INCOMPLETE_SHOWN]]
        blocks.append(lines)
    if others:
        shown = others[:ISSUES_SHOWN]
        lines = [text("first_issues", count=len(shown))]
        lines += [f"{n}. {_line(issue, view.lang)}" for n, issue in enumerate(shown, 1)]
        blocks.append(lines)
    ending = [text("full_report")]
    if issues:
        ending.append(text("disclaimer"))

    body = "\n\n".join("\n".join(lines) for lines in blocks)
    tail = "\n\n" + "\n".join(ending)
    if len(body) + len(tail) > MAX_LENGTH:
        body = body[: MAX_LENGTH - len(tail) - 1].rstrip() + "…"
    return body + tail


def _line(issue: Issue, lang: str) -> str:
    place = describe_place(issue.location, lang) if issue.location else ""
    return describe(issue, lang) + (f" ({place})" if place else "")


def works_text(works: list[CheckView], lang: str) -> str:
    if not works:
        return translate("bot.no_works", lang)
    lines = [translate("bot.works", lang).format(days=KEEP_DAYS)]
    lines += [f"{number}. {work_text(view, lang)}" for number, view in enumerate(works, 1)]
    return "\n\n".join(lines)


def work_text(view: CheckView, lang: str) -> str:
    return translate("bot.work", lang).format(
        date=view.created_at.astimezone(TASHKENT).strftime("%d.%m.%Y %H:%M"),
        name=view.source.university or translate("report.common", lang),
        state=translate(f"bot.work_{view.status.value}", lang).format(count=view.issues_count),
        until=view.delete_at.astimezone(TASHKENT).strftime("%d.%m.%Y"),
    )


def _time(moment: datetime) -> str:
    return moment.astimezone(TASHKENT).strftime("%d.%m.%Y %H:%M")


def order_text(order: OrderView, view: CheckView, tariff: Tariff, lang: str) -> str:
    fixed, remaining = fixable(view)
    text = translate("bot.order", lang).format(
        number=order.id,
        price=money(order.price),
        fixed=fixed,
        remaining=remaining,
        days=tariff.days,
        uploads=tariff.uploads,
        until=_time(order.expires_at),
    )
    if not view.source.approved:
        text += "\n\n⚠️ " + translate("report.note_draft", lang)
    return text


def free_text(view: CheckView, lang: str) -> str:
    fixed, remaining = fixable(view)
    text = translate("bot.free_offer", lang).format(fixed=fixed, remaining=remaining)
    if not view.source.approved:
        text += "\n\n⚠️ " + translate("report.note_draft", lang)
    return text


def orders_text(orders: list[OrderView], lang: str) -> str:
    lines = [translate("bot.orders", lang)]
    for order in orders:
        state = translate(f"bot.order_{order.status.value}", lang)
        if order.is_free:
            ready = "free_working" if order.status == OrderStatus.PAID else "free_ready"
            state = translate(f"bot.{ready}", lang)
        elif order.status == OrderStatus.DELIVERED:
            state = state.format(count=order.attempts_left, until=_time(order.expires_at))
        lines.append(f"№{order.id}. {state}")
    return "\n\n".join(lines)


def fix_text(view: FixView) -> str:
    """The text of the progress message of a paid file."""

    def text(key: str, **params) -> str:
        return translate(f"bot.{key}", view.lang).format(number=view.order.id, **params)

    if view.status == FixStatus.DONE:
        done = text(
            "fix_done",
            fixed=view.fixed_count,
            remaining=view.remaining_count,
            until=_time(view.delete_at),
        )
        if not view.order.has_uploads:
            return done
        order = view.order
        return f"{done}\n\n" + text(
            "uploads_left", count=order.attempts_left, until=_time(order.expires_at)
        )
    if view.status == FixStatus.FAILED:
        reason = "❌ " + translate(f"error.{view.error}", view.lang)
        if view.error == "refunded":
            return reason
        advice = "fix_failed_refund" if view.is_first else "fix_failed_again"
        if view.order.is_free:
            advice = "free_failed"
        return f"{reason}\n\n{text(advice)}"
    if view.status == FixStatus.REVIEW:
        return text("fix_review")
    started = "fix_paid" if view.is_first else "fix_queued"
    if view.order.is_free:
        started = "free_queued"
    return text("fix_running" if view.status == FixStatus.RUNNING else started)


def notice_text(view: NoticeView, lang: str) -> str:
    return translate(f"notice.{view.kind.value}", lang).format(
        order=view.order_id,
        amount=money(view.amount) if view.amount is not None else "",
        provider=(view.provider or "").capitalize(),
        reference=view.reference or "",
        similarity=round((view.similarity or 0) * 100),
        student=view.telegram_id,
        university=view.university or "",
        reason=translate(f"access_reason.{view.reason}", lang) if view.reason else "",
        date=_time(view.work_date) if view.work_date else "",
        days=ACCESS_TIME.days,
        work=view.document_id,
    )
