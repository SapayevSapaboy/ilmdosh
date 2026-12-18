"""Turns check results into texts in the language of the user."""

from dataclasses import dataclass
from datetime import date
from typing import Any

from app.i18n import load_locale, translate
from docengine.checker import CheckResult
from docengine.issues import Issue, Location, Severity
from docengine.report import ReportContent, ReportRow

SHOWN_PLACES = 3


@dataclass(frozen=True)
class TemplateSource:
    university: str
    name: str | None
    date: date | None
    approved: bool


def describe(issue: Issue, lang: str) -> str:
    """The message without its places."""
    params = {name: _value(name, value, lang) for name, value in issue.params.items()}
    message = translate(issue.message_key, lang).format(**params)
    if issue.count > 1:
        return translate("report.count", lang).format(message=message, count=issue.count)
    return message


def describe_place(location: Location, lang: str, with_excerpt: bool = True) -> str:
    parts = []
    if location.page:
        parts.append(translate("report.page", lang).format(page=location.page))
    if location.heading:
        parts.append(translate("report.place_heading", lang).format(number=location.heading))
    elif location.section:
        parts.append(translate(f"value.{location.section}", lang))
    place = ", ".join(parts)
    if with_excerpt and location.excerpt:
        place += f": «{location.excerpt}»"
    return place


def build_content(result: CheckResult, source: TemplateSource, lang: str) -> ReportContent:
    def text(key: str) -> str:
        return translate(f"report.{key}", lang)

    issues = [issue for issue in result.issues if issue.severity != Severity.INFO]
    details = [(text("university"), source.university)]
    if source.name:
        details.append((text("source"), source.name))
    shown_date = source.date.strftime("%d.%m.%Y") if source.date else text("source_date_unknown")
    details.append((text("source_date"), shown_date))
    if result.page_count:
        details.append((text("pages"), str(result.page_count)))

    notes = []
    if not source.approved:
        notes.append(text("note_draft"))
    notes.append(text("note_pages") if result.page_count else text("note_no_pages"))
    if any(issue.severity == Severity.UNCERTAIN for issue in issues):
        notes.append(text("note_uncertain"))

    return ReportContent(
        title=text("title"),
        details=details,
        incomplete_title=text("incomplete") if result.incomplete else None,
        incomplete=[_with_first_place(issue, lang) for issue in result.incomplete],
        table_title=text("issues").format(count=len(issues)) if issues else text("no_issues"),
        table_header=(
            text("column_number"),
            text("column_severity"),
            text("column_message"),
            text("column_places"),
        ),
        rows=[
            ReportRow(
                severity=translate(f"severity.{issue.severity}", lang),
                message=describe(issue, lang),
                places=_places(issue, lang),
            )
            for issue in result.issues
        ],
        notes=notes,
    )


def _with_first_place(issue: Issue, lang: str) -> str:
    message = describe(issue, lang)
    if issue.location is None:
        return message
    return f"{message} ({describe_place(issue.location, lang)})"


def _places(issue: Issue, lang: str) -> str:
    places = [describe_place(place, lang) for place in issue.locations[:SHOWN_PLACES]]
    if places and issue.count > len(places):
        places.append(translate("report.more", lang).format(count=issue.count - len(places)))
    return "\n".join(places)


def _value(name: str, value: Any, lang: str) -> Any:
    if name == "level":
        return translate(f"value.level{value}", lang)
    locale = load_locale(lang)
    for key in (f"value.{name}_{value}", f"value.{value}"):
        if key in locale:
            return locale[key]
    return value
