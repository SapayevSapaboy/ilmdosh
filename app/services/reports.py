"""Turns check results into texts in the language of the user."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.i18n import load_locale, translate
from docengine.checker import CheckResult
from docengine.fixes import FixResult, NumberChange
from docengine.issues import Issue, Location, Severity
from docengine.report import ChangeContent, ReportContent, ReportRow, ReportTable

SHOWN_PLACES = 3


@dataclass(frozen=True)
class TemplateSource:
    university: str
    name: str | None
    date: date | None
    approved: bool
    # The general check, which is not the requirement of any university.
    common: bool = False


def describe(issue: Issue, lang: str) -> str:
    """The message without its places."""
    message = _base_message(issue, lang)
    if issue.count > 1:
        return translate("report.count", lang).format(message=message, count=issue.count)
    return message


def _base_message(issue: Issue, lang: str) -> str:
    params = {name: _value(name, value, lang) for name, value in issue.params.items()}
    return translate(issue.message_key, lang).format(**params)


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


def build_content(
    result: CheckResult, source: TemplateSource, lang: str, unchecked: Sequence[str] = ()
) -> ReportContent:
    def text(key: str) -> str:
        return translate(f"report.{key}", lang)

    issues = [issue for issue in result.issues if issue.severity != Severity.INFO]
    details = _source_details(source, lang)
    if result.page_count:
        details.append((text("pages"), str(result.page_count)))

    notes = _source_notes(source, lang)
    notes.append(text("note_pages") if result.page_count else text("note_no_pages"))
    if any(issue.severity == Severity.UNCERTAIN for issue in issues):
        notes.append(text("note_uncertain"))
    if unchecked:
        items = "; ".join(translate(f"unchecked.{name}", lang) for name in unchecked)
        notes.append(text("note_unchecked").format(items=items))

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


def build_changes(result: FixResult, source: TemplateSource, lang: str) -> ChangeContent:
    """What was changed, where and how many times, and what the student still has to do."""

    def text(key: str) -> str:
        return translate(f"changes.{key}", lang)

    notes = _source_notes(source, lang)
    notes += [text("note_content"), text("note_update")]
    fixed = [
        (str(number), _base_message(issue, lang), str(issue.count), _places(issue, lang))
        for number, issue in enumerate(result.fixed, 1)
    ]
    renumbered = [_number_row(change, lang) for change in result.numbers if change.new]
    unclear = [_number_row(change, lang) for change in result.numbers if not change.new]
    tables = [
        ReportTable(
            text("fixed") if fixed else text("nothing"),
            (
                text("column_number"),
                text("column_what"),
                text("column_count"),
                text("column_where"),
            ),
            fixed,
            (10, 88, 18, 64),
        )
    ]
    header = (text("column_kind"), text("column_old"), text("column_new"), text("column_where"))
    if renumbered:
        tables.append(ReportTable(text("numbers"), header, renumbered, (50, 22, 22, 86)))
    if unclear:
        tables.append(ReportTable(text("unclear"), header, unclear, (50, 22, 22, 86)))
    if result.remaining:
        rows = [
            (str(number), describe(issue, lang), _places(issue, lang))
            for number, issue in enumerate(result.remaining, 1)
        ]
        columns = (text("column_number"), text("column_remaining"), text("column_where"))
        tables.append(ReportTable(text("remaining"), columns, rows, (10, 96, 74)))
    return ChangeContent(
        title=text("title"),
        details=_source_details(source, lang),
        incomplete_title=translate("report.incomplete", lang) if result.incomplete else None,
        incomplete=[_with_first_place(issue, lang) for issue in result.incomplete],
        tables=tables,
        notes=notes,
    )


def _number_row(change: NumberChange, lang: str) -> tuple[str, str, str, str]:
    kind = f"{change.kind}_{'reference' if change.is_reference else 'caption'}"
    return (
        translate(f"changes.{kind}", lang),
        change.old,
        change.new or "?",
        describe_place(change.location, lang),
    )


def _source_notes(source: TemplateSource, lang: str) -> list[str]:
    notes = [translate("report.note_common", lang)] if source.common else []
    return notes if source.approved else [*notes, translate("report.note_draft", lang)]


def _source_details(source: TemplateSource, lang: str) -> list[tuple[str, str]]:
    def text(key: str) -> str:
        return translate(f"report.{key}", lang)

    details = [(text("university"), text("common") if source.common else source.university)]
    if source.name:
        details.append((text("source"), source.name))
    shown_date = source.date.strftime("%d.%m.%Y") if source.date else text("source_date_unknown")
    details.append((text("source_date"), shown_date))
    return details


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
