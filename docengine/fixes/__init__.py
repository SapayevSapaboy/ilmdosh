"""Fixes the problems marked as auto_fixable. The result is a new file; the original stays."""

from dataclasses import dataclass, field, replace

from docengine.checker import (
    INCOMPLETE_KEYS,
    CheckResult,
    PageLocator,
    check_document,
    group_findings,
    inspect,
    locate,
    summarize,
)
from docengine.document import Paragraph, body_blocks, read_document
from docengine.fixes.captions import Renumbering, renumber
from docengine.fixes.contents import Entry, replace_contents, set_page
from docengine.fixes.editor import Editor, Format
from docengine.fixes.pages import fix_page_numbers, needs_page_break, set_margins, start_new_page
from docengine.integrity import IntegrityError, verify
from docengine.issues import Finding, Issue, Location, Severity
from docengine.package import DocumentError, DocxPackage, W
from docengine.rules import Context, PageMap
from docengine.template import TemplateConfig

PAGE_NUMBERS = {
    "page.number_missing",
    "page.number_position",
    "page.number_too_early",
    "page.number_start",
}


@dataclass(frozen=True)
class NumberChange:
    kind: str
    old: str
    # None: the program could not tell which table or figure is meant.
    new: str | None
    is_reference: bool
    location: Location


@dataclass(frozen=True)
class FixResult:
    data: bytes
    before: CheckResult
    after: CheckResult
    # Problems that are gone, and page breaks added to keep chapters in place.
    fixed: list[Issue]
    numbers: list[NumberChange] = field(default_factory=list)
    # Lines of the typed contents that the new contents do not have.
    lost_lines: list[Issue] = field(default_factory=list)

    @property
    def unfixed(self) -> list[Issue]:
        """Problems that should have been fixed but are still found."""
        return [issue for issue in self.after.issues if issue.auto_fixable]

    @property
    def remaining(self) -> list[Issue]:
        """What the student has to do."""
        issues = [issue for issue in self.after.issues if issue.severity != Severity.INFO]
        keys = {issue.message_key for issue in issues}
        # New contents list only what is written, so the old ones say what is missing.
        lost = [
            issue
            for issue in self.before.issues
            if issue.message_key.endswith("not_in_text") and issue.message_key not in keys
        ]
        return lost + self.lost_lines + issues

    @property
    def incomplete(self) -> list[Issue]:
        return [issue for issue in self.remaining if issue.message_key in INCOMPLETE_KEYS]


def fix_document(
    data: bytes, config: TemplateConfig, locate_pages: PageLocator | None = None
) -> FixResult:
    """Raises DocumentError for an unreadable file and IntegrityError for a changed content."""
    context, findings = inspect(DocxPackage(data), config, locate_pages)
    before = summarize(context, findings)
    fixable = [f for f in findings if f.auto_fixable and f.severity != Severity.UNCERTAIN]
    if not fixable:
        return FixResult(data, before, before, [])

    editor = Editor(DocxPackage(data), context)
    keys = {finding.message_key for finding in fixable}
    numbers: list[Renumbering] = []
    for kind in ("table", "figure"):
        if keys & {f"{kind}.number", f"{kind}.numbering", f"{kind}.label"}:
            numbers += renumber(editor, kind)
    _collect_formats(editor, fixable)
    _set_margins(editor, fixable)
    added_breaks = _add_page_breaks(editor, fixable)
    entries, lost = replace_contents(editor) if "contents.manual" in keys else ([], [])
    if keys & PAGE_NUMBERS:
        fix_page_numbers(editor)
    automatic = any(isinstance(b, Paragraph) and b.in_toc for b in context.document.blocks)
    if automatic:
        # The pages have moved, so Word must count the contents again.
        editor.update_fields_on_open()
    editor.apply_formats()
    _format_notes(editor, fixable)

    fixed_data, pages = _finish(editor, entries, locate_pages)
    verify(DocxPackage(data), DocxPackage(fixed_data), editor.journal)
    after = check_document(fixed_data, config, (lambda _: pages) if pages else None)
    if automatic:
        issues = [i for i in after.issues if i.message_key != "contents.page_mismatch"]
        after = replace(after, issues=issues)
    left = {(i.message_key, str(i.params)) for i in after.issues if i.auto_fixable}
    fixed = [
        issue
        for issue in before.issues
        if issue.auto_fixable and (issue.message_key, str(issue.params)) not in left
    ]
    return FixResult(
        data=fixed_data,
        before=before,
        after=after,
        fixed=fixed + group_findings(added_breaks, context),
        numbers=[
            NumberChange(n.kind, n.old, n.new, n.is_reference, locate(context, n.block))
            for n in numbers
        ],
        lost_lines=group_findings(
            [Finding("contents", "fix.contents_line", Severity.WARNING, i) for i in lost], context
        ),
    )


def _collect_formats(editor: Editor, findings: list[Finding]) -> None:
    config, structure = editor.context.config, editor.context.structure
    levels = {index: h.level for h in structure.headings for index in (h.index, *h.title_lines)}
    for finding in findings:
        index = finding.block
        if index is None:
            continue
        kind, _, problem = finding.message_key.partition(".")
        values: Format = {}
        name = "Text"
        if kind == "text":
            values = _format_of(config.body, problem)
        elif kind == "heading":
            level = levels.get(index, 1)  # "KIRISH" is written as a chapter is.
            name = f"Heading {level}"
            values = _format_of(getattr(config.headings, f"level{level}"), problem)
        elif kind == "reference" and problem in ("font", "size"):
            name, values = "Reference", _format_of(config.references, problem)
        elif kind == "section" and problem == "not_uppercase":
            name, values = "Heading 1", {"caps": True}
        elif kind in ("table", "figure") and problem == "alignment":
            name, values = "Caption", {"alignment": getattr(config, f"{kind}s").alignment}
        if values:
            editor.set_format(index, name, **values)


def _format_of(expected, problem: str) -> Format:
    if problem == "font":
        return {"font": expected.font}
    if problem == "size":
        return {"size_pt": expected.size_pt}
    if problem in ("line_spacing", "line_spacing_exact"):
        return {"line_spacing": expected.line_spacing}
    if problem == "alignment":
        return {"alignment": expected.alignment}
    if problem == "indent":
        return {"first_line_mm": expected.first_line_indent_mm}
    if problem in ("bold", "not_bold"):
        return {"bold": expected.bold}
    if problem == "not_uppercase":
        return {"caps": True}
    if problem in ("space_before", "space_after"):
        side = problem.removeprefix("space_")
        return {f"{side}_pt": getattr(expected, f"space_{side}_pt")}
    return {}


def _set_margins(editor: Editor, findings: list[Finding]) -> None:
    sides: dict[int, dict[str, float]] = {}
    for finding in findings:
        if finding.message_key == "page.margin" and finding.block is not None:
            section = editor.context.document.blocks[finding.block].section
            sides.setdefault(section, {})[finding.params["side"]] = finding.params["expected"]
    set_margins(editor, sides)


def _add_page_breaks(editor: Editor, findings: list[Finding]) -> list[Finding]:
    reported = {f.block for f in findings if f.message_key.endswith(".new_page")}
    added = []
    for index in needs_page_break(editor):
        start_new_page(editor, index)
        if index not in reported:
            added.append(Finding("heading", "fix.page_break", Severity.INFO, index))
    return added


def _format_notes(editor: Editor, findings: list[Finding]) -> None:
    expected = editor.context.config.references
    names = {
        "reference.note_font": {"font": expected.footnote_font},
        "reference.note_size": {"size_pt": expected.footnote_size_pt},
    }
    formats: dict[str, Format] = {}
    for finding in findings:
        if finding.message_key in names and finding.block is not None:
            for note_id in editor.context.document.blocks[finding.block].footnotes:
                formats.setdefault(note_id, {}).update(names[finding.message_key])
    if editor.footnotes is None:
        return
    for note in editor.footnotes.iterchildren(W + "footnote"):
        if values := formats.get(note.get(W + "id", "")):
            for paragraph in note.iterchildren(W + "p"):
                editor.format_paragraph(paragraph, "Footnote", values)


def _finish(
    editor: Editor, entries: list[Entry], locate_pages: PageLocator | None
) -> tuple[bytes, PageMap | None]:
    """Build the file. The page numbers of the contents are known only after a first build."""
    data = editor.build()
    if locate_pages is None:
        return data, None
    package = DocxPackage(data)
    try:
        pages = locate_pages(package)
    except DocumentError as exc:
        if exc.code != "render_failed":
            raise
        return data, None
    if not entries:
        return data, pages
    context = Context(
        read_document(package), editor.context.structure, editor.context.config, pages
    )
    positions = {block: i for i, block in enumerate(body_blocks(editor.document))}
    for entry in entries:
        page = context.printed_page(positions[editor.blocks[entry.block]])
        if page:
            set_page(entry, page)
    return editor.build(), pages


__all__ = ["FixResult", "IntegrityError", "NumberChange", "fix_document"]
