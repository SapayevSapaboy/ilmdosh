import asyncio
import json
import logging
import os
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from app.services.processing import EngineJob, EngineResult
from docengine.issues import Issue, Location, Severity

logger = logging.getLogger(__name__)

STOP_SECONDS = 10
ROOT = Path(__file__).resolve().parent.parent.parent


async def run_engine(job: EngineJob) -> EngineResult:
    """Check the file in a separate process, which really stops when this task is cancelled."""
    with tempfile.TemporaryDirectory(prefix="ilmdosh-check-") as name:
        folder = Path(name)
        await asyncio.to_thread(_write_job, folder, job)
        # The environment of the worker holds passwords, so only these names are passed on.
        env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG") if key in os.environ}
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.worker.check_file",
            name,
            cwd=ROOT,
            env=env | {"TMPDIR": name},
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await process.wait()
        finally:
            if process.returncode is None:
                await asyncio.shield(_stop(process))
        return await asyncio.to_thread(_read_result, folder)


async def _stop(process: asyncio.subprocess.Process) -> None:
    process.terminate()
    try:
        async with asyncio.timeout(STOP_SECONDS):
            await process.wait()
    except TimeoutError:
        process.kill()
        await process.wait()


def _write_job(folder: Path, job: EngineJob) -> None:
    source = asdict(job.source)
    source["date"] = job.source.date.isoformat() if job.source.date else None
    body = {
        "config": job.config.to_json(),
        "source": source,
        "lang": job.lang,
        "fix": job.fix,
        "fingerprint": job.fingerprint,
    }
    (folder / "job.json").write_text(json.dumps(body), encoding="utf-8")
    (folder / "source").write_bytes(job.data)


def _read_result(folder: Path) -> EngineResult:
    try:
        result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        logger.error("The check process died without a result")
        return EngineResult(error="internal")
    if "error" in result:
        if "detail" in result:
            logger.error("The check process failed: %s", result["detail"])
        detail = result.get("detail")
        return EngineResult(error=result["error"], detail=detail[:200] if detail else None)
    if "fixed_count" in result:
        return EngineResult(
            fixed=(folder / "fixed.docx").read_bytes(),
            changes=(folder / "changes.docx").read_bytes(),
            **result,
        )
    return EngineResult(
        issues=[_issue(issue) for issue in result["issues"]],
        page_count=result["page_count"],
        converted=result["converted"],
        report=(folder / "report.pdf").read_bytes(),
    )


def _issue(data: dict) -> Issue:
    places = [Location(**place) for place in data["locations"]]
    return Issue(**data | {"severity": Severity(data["severity"]), "locations": places})
