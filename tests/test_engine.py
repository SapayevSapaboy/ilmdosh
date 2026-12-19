"""The real check process with LibreOffice, and the real storage."""

import asyncio
import shutil
from datetime import date
from pathlib import Path

import pytest

from app.engine import server, wire
from app.engine.alive import is_alive
from app.repositories.health import ENGINE_KEY
from app.services.processing import EngineJob
from app.services.reports import TemplateSource
from app.worker.engine import RemoteEngine, keep_watch
from docengine.rendering import _convert
from tests.fakes import SECRET_WORDS, docx
from tests.thesis import config

pytestmark = pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice is not installed")

SOURCE = TemplateSource("Test universiteti", "Nizom", date(2025, 1, 1), True)


@pytest.fixture
async def engine():
    """The server of the engine container on a free port, and the client of the worker."""
    listener = await asyncio.start_server(server.serve, "127.0.0.1", 0, limit=wire.HEADER_BYTES)
    async with listener:
        yield RemoteEngine("127.0.0.1", listener.sockets[0].getsockname()[1], connect_seconds=2)


def job(data: bytes) -> EngineJob:
    return EngineJob(data, config(), SOURCE, "uz", confirmed=True)


def processes(name: bytes) -> list[str]:
    found = []
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            if name in (entry / "cmdline").read_bytes():
                found.append(entry.name)
        except OSError:
            pass
    return found


async def test_docx_and_old_doc_are_checked(engine):
    data = docx(SECRET_WORDS)
    old = await asyncio.to_thread(_convert, data, "docx", "doc", "doc:MS Word 97", 120)
    assert old.startswith(b"\xd0\xcf\x11\xe0")
    results = await asyncio.gather(engine(job(data)), engine(job(old)))
    for result, converted in zip(results, (False, True), strict=True):
        assert result.error is None and result.converted is converted
        assert result.page_count == 1 and result.report.startswith(b"%PDF")
        assert "section.missing" in {issue.message_key for issue in result.issues}
        # Words of the work are only in the report.
        assert SECRET_WORDS not in str(result.issues)


async def test_file_that_is_not_a_dissertation_is_asked_about(engine):
    letter = EngineJob(docx("Hurmatli rektor, ariza yozaman."), config(), SOURCE, "uz")
    result = await engine(letter)
    assert result.error == "not_a_thesis" and not result.issues and not result.report


async def test_worker_tells_that_the_engine_is_alive(engine, monkeypatch):
    class Redis:
        def __init__(self):
            self.keys = {}

        async def set(self, key, value, ex):
            self.keys[key] = ex

    monkeypatch.setattr("app.worker.engine.WATCH_SECONDS", 0.01)
    host, port = engine._address
    for address, seen in ((port, True), (1, False)):
        redis = Redis()
        watch = asyncio.create_task(keep_watch(host, address, redis))
        await asyncio.sleep(0.5)
        assert not watch.done()
        watch.cancel()
        assert (ENGINE_KEY in redis.keys) is seen


async def test_bad_files_give_a_code(engine):
    encrypted = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + "EncryptedPackage".encode("utf-16-le")
    results = await asyncio.gather(
        engine(job(b"%PDF-1.7")), engine(job(b"")), engine(job(encrypted))
    )
    assert [result.error for result in results] == ["not_docx", "not_docx", "encrypted"]


async def test_cancelled_check_leaves_no_processes(engine):
    task = asyncio.create_task(engine(job(docx("Matn " * 20000))))
    for _ in range(200):
        await asyncio.sleep(0.05)
        if processes(b"soffice"):
            break
    assert processes(b"soffice")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    for _ in range(100):  # The engine notices that nobody waits any more.
        await asyncio.sleep(0.05)
        if not processes(b"check_file") and not processes(b"soffice"):
            break
    assert processes(b"check_file") == [] and processes(b"soffice") == []


async def test_file_is_stopped_when_its_time_is_over():
    with pytest.raises(TimeoutError):
        await server.run({"job.json": b"{}", "source": b""}, seconds=0)
    assert processes(b"check_file") == []


async def test_check_process_gets_no_secrets(monkeypatch):
    seen = {}

    async def spy(*args, env, **options):
        seen.update(env)
        raise OSError

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    monkeypatch.setenv("BOT_TOKEN", "secret")
    with pytest.raises(OSError):
        await server.run({})
    assert seen.keys() <= {"PATH", "HOME", "LANG", "TMPDIR"}


async def test_engine_says_that_it_is_alive(engine):
    assert await is_alive(engine._address[1])
    with pytest.raises(OSError):
        await is_alive(1)


@pytest.mark.parametrize(
    "answer",
    [
        b"",
        b"not json\n",
        b"[]\n",
        b'{"../../etc/passwd": 1}\nx',
        b'{"report.pdf": -1}\n',
        b'{"report.pdf": 999999999999}\n',
        b'{"report.pdf": 10}\nshort',
        b"x" * 100_000,
        b"{}\n",
    ],
)
async def test_worker_does_not_trust_the_engine(answer):
    async def hostile(reader, writer):
        await wire.receive(reader, server.JOB)
        writer.write(answer)
        writer.close()

    listener = await asyncio.start_server(hostile, "127.0.0.1", 0)
    async with listener:
        client = RemoteEngine("127.0.0.1", listener.sockets[0].getsockname()[1])
        assert (await client(job(b"file"))).error == "internal"


async def test_worker_waits_for_the_engine_only_for_some_time():
    with pytest.raises(TimeoutError):
        await RemoteEngine("127.0.0.1", 1, connect_seconds=0.2)(job(b"file"))
