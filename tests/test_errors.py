"""Errors reach Sentry without words of works, names and keys."""

import asyncio
import gzip
import http.server
import json
import logging
import sys
import threading

import pytest

from app.config import load_settings
from app.errors import KEPT, KEY, ErrorEvents, SentrySender, ship
from app.logs import SafeFormatter, log_failure
from tests.fakes import SECRET_WORDS, open_redis


@pytest.fixture
async def redis():
    redis = open_redis(load_settings())
    await redis.flushdb()
    yield redis
    await redis.flushdb()
    await redis.aclose()


@pytest.fixture
def sentry():
    """A server that remembers what Sentry would receive."""
    received = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            received.append(body.decode())
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://public@127.0.0.1:{server.server_port}/1", received
    server.shutdown()


def fail(name: str) -> None:
    """The message and the local variables hold words of a student."""
    words = SECRET_WORDS
    logger = logging.getLogger(name)
    try:
        raise ValueError(words)
    except ValueError as exc:
        if name.startswith("app."):
            log_failure(logger, "Check 17", exc)
        else:
            logger.exception("Update %s", words)


async def test_errors_travel_without_personal_data(redis, sentry):
    dsn, received = sentry
    handler = ErrorEvents("worker")
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        fail("app.worker")
        fail("library")
        logging.getLogger("library").error(SECRET_WORDS)
        logging.getLogger("app.worker").warning("Not an error")
    finally:
        root.removeHandler(handler)
    await ship(handler, redis)
    assert not handler.events and await redis.llen(KEY) == 3

    assert await SentrySender(dsn).forward(redis) == 3
    assert await redis.llen(KEY) == 0
    for _ in range(50):
        if len(received) == 3:
            break
        await asyncio.sleep(0.1)
    sent = "\n".join(received)
    assert len(received) == 3 and SECRET_WORDS not in sent
    assert "Check 17 failed: ValueError at test_errors.py" in sent
    assert "ValueError at test_errors.py" in received[1]
    event = json.loads(received[0].splitlines()[2])
    assert event["tags"] == {"service": "worker"} and event["fingerprint"][0] == "app.worker"
    assert not {"user", "request", "exception", "breadcrumbs", "extra"} & {
        key for key, value in event.items() if value
    }


async def test_errors_wait_for_redis_and_do_not_fill_it(redis):
    handler = ErrorEvents("api")
    for number in range(KEPT + 20):
        handler.emit(logging.LogRecord("app.x", 40, "", 0, f"Check {number}", (), None))
    assert len(handler.events) == KEPT

    class Broken:
        def pipeline(self, **_):
            raise ConnectionError

    with pytest.raises(ConnectionError):
        await ship(handler, Broken())
    assert len(handler.events) == KEPT
    await ship(handler, redis)
    assert await redis.llen(KEY) == KEPT and await redis.ttl(KEY) > 0
    assert json.loads(await redis.lindex(KEY, -1))["message"] == f"Check {KEPT + 19}"


def test_errors_of_libraries_are_logged_without_their_messages():
    try:
        raise ValueError(SECRET_WORDS)
    except ValueError:
        record = logging.LogRecord("library", 40, "", 0, "Failed", (), sys.exc_info())
    logging.Formatter().format(record)  # Another handler keeps the whole text in the record.
    line = SafeFormatter().format(record)
    assert "ValueError at test_errors.py" in line and SECRET_WORDS not in line
