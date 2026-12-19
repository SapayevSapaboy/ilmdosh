"""Sends a file to the engine container and reads what it has found."""

import asyncio
import json
import logging
from dataclasses import asdict

from redis.asyncio import Redis

from app.engine.alive import is_alive
from app.engine.server import JOB, RESULT
from app.engine.wire import HEADER_BYTES, WireError, receive, send
from app.logs import log_failure
from app.repositories.health import ENGINE_KEY
from app.services.processing import EngineJob, EngineResult
from docengine.issues import Issue, Location, Severity

logger = logging.getLogger(__name__)

# The engine needs some time to start again after an update or a crash.
CONNECT_SECONDS = 60
WATCH_SECONDS = 20
ALIVE_SECONDS = 70


async def keep_watch(host: str, port: int, redis: Redis) -> None:
    """Only the worker can reach the engine, so it tells the others that the engine is alive."""
    while True:
        try:
            if await is_alive(port, host):
                await redis.set(ENGINE_KEY, 1, ex=ALIVE_SECONDS)
        except Exception as exc:
            log_failure(logger, "The engine", exc)
        await asyncio.sleep(WATCH_SECONDS)


class RemoteEngine:
    """Cancelling a call closes the connection, and the engine stops the work."""

    def __init__(self, host: str, port: int, connect_seconds: float = CONNECT_SECONDS) -> None:
        self._address = host, port
        self._connect_seconds = connect_seconds

    async def __call__(self, job: EngineJob) -> EngineResult:
        reader, writer = await self._connect()
        try:
            await send(writer, _files(job), JOB)
            return _result(await receive(reader, RESULT))
        except (WireError, ConnectionError):
            # Out of memory or out of time: the file is too heavy.
            logger.error("The engine has not finished a file")
            return EngineResult(error="internal")
        finally:
            writer.close()

    async def _connect(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        async with asyncio.timeout(self._connect_seconds):
            while True:
                try:
                    return await asyncio.open_connection(*self._address, limit=HEADER_BYTES)
                except OSError:
                    await asyncio.sleep(1)


def _files(job: EngineJob) -> dict[str, bytes]:
    source = asdict(job.source)
    source["date"] = job.source.date.isoformat() if job.source.date else None
    body = {
        "config": job.config.to_json(),
        "source": source,
        "lang": job.lang,
        "fix": job.fix,
        "fingerprint": job.fingerprint,
        "confirmed": job.confirmed,
    }
    return {"job.json": json.dumps(body).encode(), "source": job.data}


def _result(files: dict[str, bytes]) -> EngineResult:
    if "result.json" not in files:
        logger.error("The check process died without a result")
        return EngineResult(error="internal")
    result = json.loads(files["result.json"])
    if "error" in result:
        if "detail" in result:
            logger.error("The check process failed: %s", result["detail"])
        detail = result.get("detail")
        return EngineResult(error=result["error"], detail=detail[:200] if detail else None)
    if "fixed_count" in result:
        return EngineResult(fixed=files["fixed.docx"], changes=files["changes.docx"], **result)
    return EngineResult(
        issues=[_issue(issue) for issue in result["issues"]],
        page_count=result["page_count"],
        converted=result["converted"],
        report=files["report.pdf"],
    )


def _issue(data: dict) -> Issue:
    places = [Location(**place) for place in data["locations"]]
    return Issue(**data | {"severity": Severity(data["severity"]), "locations": places})
