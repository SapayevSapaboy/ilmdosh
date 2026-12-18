"""Checks one untrusted file in its own process: python -m app.worker.check_file <folder>

The process gets no secrets: only the file, the template and the language of the report.
"""

import json
import signal
import sys
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

from app.i18n import translate
from app.services.reports import TemplateSource, build_content
from docengine.checker import check_document
from docengine.package import DocumentError
from docengine.rendering import convert_to_docx, is_old_word, locate_pages
from docengine.report import build_report
from docengine.template import TemplateConfig


def check(folder: Path) -> dict:
    job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    source = job["source"]
    source["date"] = date.fromisoformat(source["date"]) if source["date"] else None
    data = (folder / "source").read_bytes()
    converted = is_old_word(data)
    if converted:
        data = convert_to_docx(data)
    result = check_document(data, TemplateConfig.model_validate(job["config"]), locate_pages)
    content = build_content(result, TemplateSource(**source), job["lang"])
    if converted:
        note = translate("report.note_converted", job["lang"])
        content = replace(content, notes=[note, *content.notes])
    (folder / "report.pdf").write_bytes(build_report(content))
    issues = [asdict(issue) for issue in result.issues]
    for issue in issues:
        for place in issue["locations"]:
            del place["excerpt"]
    return {"issues": issues, "page_count": result.page_count, "converted": converted}


def main(folder: Path) -> None:
    # On timeout the parent asks politely first, so that LibreOffice is stopped too.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        result = check(folder)
    except DocumentError as exc:
        result = {"error": exc.code}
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
