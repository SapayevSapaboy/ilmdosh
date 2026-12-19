"""Opens the files of students: python -m app.engine.server

Runs in a container without secrets, database and internet. Every file gets its own process,
which is stopped when its time is over or when the worker does not wait for it any more.
"""

import asyncio
import logging
import os
import signal
import sys
import tempfile
from pathlib import Path

from app.engine.wire import HEADER_BYTES, WireError, receive, send
from app.logs import log_failure, setup_logging
from app.services.processing import TIMEOUT_SECONDS

logger = logging.getLogger(__name__)

PORT = 8100
STOP_SECONDS = 10
ROOT = Path(__file__).resolve().parent.parent.parent
JOB = frozenset({"job.json", "source"})
RESULT = frozenset({"result.json", "report.pdf", "fixed.docx", "changes.docx"})


async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        files = await receive(reader, JOB)
        if files:  # An empty request only asks whether the engine is alive.
            files = await run(files, gone=reader.read())
        await send(writer, files, RESULT)
    except (WireError, ConnectionError, TimeoutError) as exc:
        log_failure(logger, "A request to the engine", exc)
    finally:
        writer.close()


async def run(job: dict[str, bytes], gone=None, seconds: float = TIMEOUT_SECONDS) -> dict:
    """Returns the files of the result. gone: ends when the worker has closed the connection."""
    with tempfile.TemporaryDirectory(prefix="ilmdosh-check-") as name:
        folder = Path(name)
        await asyncio.to_thread(_write, folder, job)
        env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG") if key in os.environ}
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.engine.check_file",
            name,
            cwd=ROOT,
            env=env | {"TMPDIR": name},
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        waits = [asyncio.ensure_future(work) for work in (process.wait(), gone) if work]
        try:
            await asyncio.wait(waits, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()
            stopped = process.returncode is None
            if stopped:
                await asyncio.shield(_stop(process))
        if stopped:
            raise TimeoutError
        return await asyncio.to_thread(_read, folder)


async def _stop(process: asyncio.subprocess.Process) -> None:
    process.terminate()
    try:
        async with asyncio.timeout(STOP_SECONDS):
            await process.wait()
    except TimeoutError:
        process.kill()
        await process.wait()


def _write(folder: Path, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        (folder / name).write_bytes(data)


def _read(folder: Path) -> dict[str, bytes]:
    return {name: (folder / name).read_bytes() for name in RESULT if (folder / name).is_file()}


async def main() -> None:
    setup_logging("INFO")
    server = await asyncio.start_server(serve, "0.0.0.0", PORT, limit=HEADER_BYTES)
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, server.close)
    logger.info("The engine is ready")
    await server.wait_closed()


if __name__ == "__main__":
    asyncio.run(main())
