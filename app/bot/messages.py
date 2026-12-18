"""Longer messages of the bot. Plain text only, so names need no escaping."""

from collections import Counter

from app.i18n import translate
from app.models.enums import CheckStatus
from app.services.checks import KEEP_DAYS, CheckView
from app.services.limits import TASHKENT
from app.services.reports import TemplateSource, describe, describe_place
from docengine.checker import INCOMPLETE_KEYS
from docengine.issues import Issue, Severity

# Telegram allows 4096.
MAX_LENGTH = 4000
ISSUES_SHOWN = 10
INCOMPLETE_SHOWN = 8


def source_lines(source: TemplateSource, lang: str) -> list[str]:
    """Which requirements are used, and how far they can be trusted."""
    if source.common:
        return [translate("bot.source_common", lang)]
    date = source.date.strftime("%d.%m.%Y") if source.date else None
    details = {
        "report.university": source.university,
        "report.source": source.name,
        "report.source_date": date or translate("report.source_date_unknown", lang),
    }
    lines = [f"{translate(key, lang)}: {value}" for key, value in details.items() if value]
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
