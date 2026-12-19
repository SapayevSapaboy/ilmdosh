"""Checks or fixes one untrusted file in its own process: python -m app.engine.check_file <folder>

The process gets no secrets: only the file, the template and the language of the report.
"""

import json
import signal
import sys
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

from app.i18n import translate
from app.services.reports import TemplateSource, build_changes, build_content
from docengine.checker import check_document
from docengine.fingerprint import fingerprint, similarity
from docengine.fixes import fix_document
from docengine.integrity import IntegrityError
from docengine.package import DocumentError
from docengine.rendering import convert_to_docx, is_old_word, locate_pages
from docengine.report import build_change_report, build_report
from docengine.template import TemplateConfig, unchecked


def check(folder: Path) -> dict:
    job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    source = job["source"]
    source["date"] = date.fromisoformat(source["date"]) if source["date"] else None
    data = (folder / "source").read_bytes()
    converted = is_old_word(data)
    if converted:
        data = convert_to_docx(data)
    config, source = TemplateConfig.model_validate(job["config"]), TemplateSource(**source)
    note = [translate("report.note_converted", job["lang"])] if converted else []
    if job["fix"]:
        return _fix(folder, data, config, source, job, note)
    result = check_document(data, config, locate_pages)
    if not result.looks_like_thesis and not job["confirmed"]:
        return {"error": "not_a_thesis"}
    content = build_content(result, source, job["lang"], unchecked(config))
    content = replace(content, notes=note + content.notes)
    (folder / "report.pdf").write_bytes(build_report(content))
    issues = [asdict(issue) for issue in result.issues]
    for issue in issues:
        for place in issue["locations"]:
            del place["excerpt"]
    return {"issues": issues, "page_count": result.page_count, "converted": converted}


def _fix(
    folder: Path,
    data: bytes,
    config: TemplateConfig,
    source: TemplateSource,
    job: dict,
    note: list[str],
) -> dict:
    result = fix_document(data, config, locate_pages)
    content = build_changes(result, source, job["lang"])
    content = replace(content, notes=note + content.notes)
    (folder / "fixed.docx").write_bytes(result.data)
    (folder / "changes.docx").write_bytes(build_change_report(content))
    known = job["fingerprint"]
    return {
        "fixed_count": len(result.fixed),
        "remaining_count": len(result.remaining),
        "fingerprint": fingerprint(data),
        "similarity": None if known is None else similarity(data, known),
    }


def main(folder: Path) -> None:
    # On timeout the parent asks politely first, so that LibreOffice is stopped too.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        result = check(folder)
    except DocumentError as exc:
        result = {"error": exc.code}
    except IntegrityError as exc:
        result = {"error": "integrity", "detail": exc.code}
    except Exception as exc:
        # The message may quote the file, so only the type and the line are reported.
        trace = exc.__traceback__
        while trace.tb_next:
            trace = trace.tb_next
        place = f"{Path(trace.tb_frame.f_code.co_filename).name}:{trace.tb_lineno}"
        result = {"error": "internal", "detail": f"{type(exc).__name__} at {place}"}
    (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
