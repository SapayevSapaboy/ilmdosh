"""The real check process with LibreOffice, and the real storage."""

import asyncio
import os
import shutil
import uuid
from datetime import date
from pathlib import Path

import pytest

from app.config import load_settings
from app.services.processing import EngineJob
from app.services.reports import TemplateSource
from app.storage import S3Storage
from app.worker.engine import run_engine
from docengine.rendering import _convert
from tests.fakes import SECRET_WORDS, docx
from tests.thesis import config

pytestmark = pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice is not installed")

SOURCE = TemplateSource("Test universiteti", "Nizom", date(2025, 1, 1), True)


def job(data: bytes) -> EngineJob:
    return EngineJob(data, config(), SOURCE, "uz")


def processes(name: bytes) -> list[str]:
    found = []
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            if name in (entry / "cmdline").read_bytes():
                found.append(entry.name)
        except OSError:
            pass
    return found


async def test_docx_and_old_doc_are_checked():
    data = docx(SECRET_WORDS)
    old = await asyncio.to_thread(_convert, data, "docx", "doc", "doc:MS Word 97", 120)
    assert old.startswith(b"\xd0\xcf\x11\xe0")
    results = await asyncio.gather(run_engine(job(data)), run_engine(job(old)))
    for result, converted in zip(results, (False, True), strict=True):
        assert result.error is None and result.converted is converted
        assert result.page_count == 1 and result.report.startswith(b"%PDF")
        assert "section.missing" in {issue.message_key for issue in result.issues}
        # Words of the work are only in the report.
        assert SECRET_WORDS not in str(result.issues)


async def test_bad_files_give_a_code():
    encrypted = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + "EncryptedPackage".encode("utf-16-le")
    results = await asyncio.gather(
        run_engine(job(b"%PDF-1.7")), run_engine(job(b"")), run_engine(job(encrypted))
    )
    assert [result.error for result in results] == ["not_docx", "not_docx", "encrypted"]


async def test_cancelled_check_leaves_no_processes():
    task = asyncio.create_task(run_engine(job(docx("Matn " * 20000))))
    for _ in range(200):
        await asyncio.sleep(0.05)
        if processes(b"soffice"):
            break
    assert processes(b"soffice")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.3)
    assert processes(b"check_file") == [] and processes(b"soffice") == []


async def test_check_process_gets_no_secrets(monkeypatch):
    seen = {}

    async def spy(*args, env, **options):
        seen.update(env)
        raise OSError

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    monkeypatch.setenv("BOT_TOKEN", "secret")
    with pytest.raises(OSError):
        await run_engine(job(b""))
    assert seen.keys() <= {"PATH", "HOME", "LANG", "TMPDIR"}


@pytest.mark.skipif(os.environ.get("TEST_POSTGRES") != "1", reason="needs the services")
async def test_storage_keeps_and_deletes_files():
    storage, key = S3Storage(load_settings()), f"tests/{uuid.uuid4().hex}"
    await storage.put(key, b"data")
    try:
        assert await storage.get(key) == b"data"
    finally:
        await storage.delete(key, key + "-missing")
    with pytest.raises(Exception, match="NoSuchKey"):
        await storage.get(key)
