"""Checks a DOCX against a template. The file itself is never changed."""

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from docengine.document import Paragraph, read_document
from docengine.issues import Finding, Issue, Location, Severity
from docengine.package import DocumentError, DocxPackage
from docengine.rules import RULES, Context, PageMap
from docengine.structure import analyze
from docengine.template import SectionKey, TemplateConfig

# Problems that mean a part of the work is not written yet.
INCOMPLETE_KEYS = {
    "section.missing",
    "section.empty",
    "heading.empty",
    "contents.not_in_text",
    "contents.section_not_in_text",
    "volume.chapters",
    "volume.too_short",
}
MAX_LOCATIONS = 20
EXCERPT_WORDS = 7
SEVERITY_ORDER = [Severity.ERROR, Severity.WARNING, Severity.UNCERTAIN, Severity.INFO]

PageLocator = Callable[[DocxPackage], PageMap]


@dataclass(frozen=True)
class CheckResult:
    issues: list[Issue]
    page_count: int | None
    # False for a letter, a contract or an article: there are neither chapters nor contents.
    looks_like_thesis: bool = True

    @property
    def incomplete(self) -> list[Issue]:
        """What has to be written before the formatting matters."""
        return [issue for issue in self.issues if issue.message_key in INCOMPLETE_KEYS]


def check_document(
    data: bytes, config: TemplateConfig, locate_pages: PageLocator | None = None
) -> CheckResult:
    """Raises DocumentError when the file cannot be read.

    Without pages the result has no page numbers and the volume is not checked.
    """
    context, findings = inspect(DocxPackage(data), config, locate_pages)
    return summarize(context, findings)


def summarize(context: Context, findings: list[Finding]) -> CheckResult:
    structure = context.structure
    return CheckResult(
        group_findings(findings, context),
        context.pages.total if context.pages else None,
        any(h.numbers for h in structure.main_chapters)
        or structure.section(SectionKey.CONTENTS) is not None
        or bool(structure.contents),
    )


def inspect(
    package: DocxPackage, config: TemplateConfig, locate_pages: PageLocator | None = None
) -> tuple[Context, list[Finding]]:
    """The analysed document and every single problem, before grouping."""
    document = read_document(package)
    if not any(isinstance(b, Paragraph) and b.text for b in document.blocks):
        raise DocumentError("empty")
    pages = None
    if locate_pages:
        try:
            pages = locate_pages(package)
        except DocumentError as exc:
            if exc.code != "render_failed":
                raise
    context = Context(document, analyze(document, config), config, pages)
    return context, [finding for rule in RULES for finding in rule.check(context)]


def group_findings(findings: Iterable[Finding], context: Context) -> list[Issue]:
    """Join equal problems: one issue "300 paragraphs" instead of 300 issues."""
    groups: dict[str, list[Finding]] = {}
    for finding in findings:
        key = json.dumps([finding.message_key, finding.severity, finding.params], sort_keys=True)
        groups.setdefault(key, []).append(finding)
    issues = []
    for group in groups.values():
        first = group[0]
        blocks = list(dict.fromkeys(f.block for f in group if f.block is not None))
        issues.append(
            Issue(
                type=first.type,
                severity=first.severity,
                message_key=first.message_key,
                params=first.params,
                auto_fixable=first.auto_fixable and first.severity != Severity.UNCERTAIN,
                count=len(group),
                locations=[locate(context, block) for block in sorted(blocks)[:MAX_LOCATIONS]],
            )
        )
    # The sort is stable, so issues of one severity keep the order of the rules.
    return sorted(issues, key=lambda issue: SEVERITY_ORDER.index(issue.severity))


def locate(context: Context, index: int) -> Location:
    structure = context.structure
    heading = next(
        (h for h in reversed(structure.headings) if h.index <= index and h.numbers), None
    )
    if heading and structure.zones[heading.index] != structure.zones[index]:
        heading = None
    block = context.document.blocks[index]
    text = block.full_text if isinstance(block, Paragraph) else " ".join(map(" ".join, block.rows))
    words = text.split()
    excerpt = " ".join(words[:EXCERPT_WORDS])[:80]
    zone = structure.zones[index]
    return Location(
        page=context.page(index),
        section=zone.value if zone else None,
        heading=".".join(map(str, heading.numbers)) if heading else None,
        excerpt=excerpt + ("…" if len(words) > EXCERPT_WORDS else "") if excerpt else None,
    )
