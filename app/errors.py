"""Errors of all services, sent to Sentry without any data of students.

Every service puts its errors into Redis. Only the bot, which has access to the internet,
sends them on: the worker and the copies of the database have none.
"""

import asyncio
import json
import logging
import re
from collections import deque
from contextlib import suppress

import sentry_sdk
from redis.asyncio import Redis

from app.logs import place_of

KEY = "errors"
KEPT = 500
KEPT_SECONDS = 7 * 24 * 3600
INTERVAL_SECONDS = 5
FLUSH_SECONDS = 10


class ErrorEvents(logging.Handler):
    """Collects errors. Only our own messages are known to hold no personal data."""

    def __init__(self, service: str) -> None:
        super().__init__(logging.ERROR)
        self._service = service
        self.events: deque[dict] = deque(maxlen=KEPT)

    def emit(self, record: logging.LogRecord) -> None:
        own = record.name.startswith("app.")
        message = record.getMessage() if own else "An error of a library"
        if not own and record.exc_info and record.exc_info[1]:
            exc = record.exc_info[1]
            message = f"{type(exc).__name__} at {place_of(exc)}"
        self.events.append(
            {
                "message": message[:500],
                "logger": record.name,
                "service": self._service,
                "time": record.created,
            }
        )


def collect(service: str) -> ErrorEvents:
    handler = ErrorEvents(service)
    logging.getLogger().addHandler(handler)
    return handler


async def ship(handler: ErrorEvents, redis: Redis) -> None:
    """Put the collected errors into Redis. They are kept here while Redis is not available."""
    while handler.events:
        event = handler.events[0]
        async with redis.pipeline(transaction=True) as pipe:
            pipe.rpush(KEY, json.dumps(event))
            pipe.ltrim(KEY, -KEPT, -1)
            pipe.expire(KEY, KEPT_SECONDS)
            await pipe.execute()
        with suppress(IndexError):
            handler.events.popleft()


async def keep_shipping(handler: ErrorEvents, redis: Redis) -> None:
    while True:
        # A failure is not logged: it would become one more error to ship.
        with suppress(Exception):
            await ship(handler, redis)
        await asyncio.sleep(INTERVAL_SECONDS)


class SentrySender:
    def __init__(self, dsn: str) -> None:
        # Nothing is collected automatically: variables and requests hold personal data.
        self._client = sentry_sdk.Client(
            dsn=dsn,
            default_integrations=False,
            auto_enabling_integrations=False,
            max_breadcrumbs=0,
            server_name="ilmdosh",
        )

    def send(self, event: dict) -> None:
        self._client.capture_event(
            {
                "message": event["message"],
                "level": "error",
                "logger": event["logger"],
                "timestamp": event["time"],
                "tags": {"service": event["service"]},
                # Numbers of works differ, the problem is the same.
                "fingerprint": [event["logger"], re.sub(r"\d+", "N", event["message"])],
            }
        )

    async def forward(self, redis: Redis) -> int:
        count = 0
        while data := await redis.lpop(KEY):
            self.send(json.loads(data))
            count += 1
        if count:
            await asyncio.to_thread(self._client.flush, FLUSH_SECONDS)
        return count

    async def run(self, redis: Redis) -> None:
        while True:
            try:
                await self.forward(redis)
            except Exception as exc:
                logging.getLogger(__name__).warning("Sentry: %s", type(exc).__name__)
            await asyncio.sleep(INTERVAL_SECONDS)
