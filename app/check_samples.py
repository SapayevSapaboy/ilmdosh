"""Check every DOCX of a folder: python -m app.check_samples <folder> --template <file>.yaml

Reports are written to <folder>/reports. With --fix the fixed files and the lists of changes
are written to <folder>/fixed; the original files are never changed.
The console never shows any text of the documents.
"""

import argparse
import sys
import time
from pathlib import Path

from app.i18n import translate
from app.load_template import read_template
from app.services.reports import (
    TemplateSource,
    build_changes,
    build_content,
    describe,
    describe_place,
)
from docengine.checker import check_document
from docengine.fixes import IntegrityError, fix_document
from docengine.package import DocumentError
from docengine.rendering import locate_pages
from docengine.report import build_change_report, build_report
from docengine.template import TemplateConfig


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--template", type=Path, required=True)
    parser.add_argument("--lang", choices=("uz", "ru"), default="uz")
    parser.add_argument("--fix", action="store_true")
    args = parser.parse_args()

    template = read_template(args.template)
    source = TemplateSource(
        university=template.university.name if template.university else "",
        name=template.source_name,
        date=template.source_date,
        approved=False,
    )
    reports = args.folder / "reports"
    reports.mkdir(exist_ok=True)
    failed = False
    files = sorted(args.folder.glob("*.docx"))
    for number, path in enumerate((f for f in files if not f.name.startswith("~$")), 1):
        started = time.monotonic()
        print(f"=== {number}")
        try:
            result = check_document(path.read_bytes(), template.config, locate_pages)
            report = build_report(build_content(result, source, args.lang))
        except DocumentError as exc:
            failed = True
            print(translate(f"error.{exc.code}", args.lang))
            continue
        (reports / f"{path.stem}.pdf").write_bytes(report)
        if result.incomplete:
            print("!", translate("report.incomplete", args.lang))
        for issue in result.issues:
            places = "; ".join(describe_place(p, args.lang, False) for p in issue.locations[:4])
            print(f"[{issue.severity}] {describe(issue, args.lang)} | {places}")
        print(f"{result.page_count} p., {time.monotonic() - started:.1f} s")
        if args.fix:
            failed |= not _fix(path, template.config, source, args.lang)
    return int(failed)


def _fix(path: Path, config: TemplateConfig, source: TemplateSource, lang: str) -> bool:
    started = time.monotonic()
    try:
        result = fix_document(path.read_bytes(), config, locate_pages)
    except (DocumentError, IntegrityError) as exc:
        integrity = isinstance(exc, IntegrityError)
        print(translate("error.integrity" if integrity else f"error.{exc.code}", lang), exc.code)
        return False
    folder = path.parent / "fixed"
    folder.mkdir(exist_ok=True)
    (folder / path.name).write_bytes(result.data)
    report = build_change_report(build_changes(result, source, lang))
    (folder / f"{path.stem} - {translate('changes.file', lang)}.docx").write_bytes(report)
    for title, issues in (("+", result.fixed), ("!", result.unfixed), ("-", result.remaining)):
        for issue in issues:
            print(title, describe(issue, lang))
    changed = [n for n in result.numbers if n.new]
    print(f"numbers: {len(changed)}, unclear: {len(result.numbers) - len(changed)}")
    print(f"{result.after.page_count} p., {time.monotonic() - started:.1f} s")
    return not result.unfixed


if __name__ == "__main__":
    sys.exit(main())
