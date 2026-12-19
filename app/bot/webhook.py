"""Updates that Telegram sends to the server itself."""

import asyncio
import hmac
import json
import logging

from aiogram import Bot, Dispatcher
from aiohttp import web

from app.logs import log_failure

logger = logging.getLogger(__name__)

PATH = "/telegram/webhook"
PORT = 8080
MAX_BODY_BYTES = 1024 * 1024
# Work that has begun is finished before the bot stops.
STOP_SECONDS = 25


class Webhook:
    def __init__(self, bot: Bot, dispatcher: Dispatcher, secret: str, at_once: int) -> None:
        self._bot, self._dispatcher = bot, dispatcher
        self._secret = secret.encode()
        self._slots = asyncio.Semaphore(at_once)
        self._tasks: set[asyncio.Task] = set()

    async def receive(self, request: web.Request) -> web.Response:
        given = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not hmac.compare_digest(given.encode("utf-8", "replace"), self._secret):
            return web.Response(status=401)
        try:
            update = json.loads((await request.read()).decode())
        except ValueError:
            return web.Response(status=400)
        # While everything is busy, Telegram waits and keeps the other updates.
        await self._slots.acquire()
        task = asyncio.create_task(self._handle(update))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        # An answer before the work is done: Telegram repeats an update after a minute.
        return web.Response()

    async def _handle(self, update: dict) -> None:
        try:
            await self._dispatcher.feed_raw_update(self._bot, update)
        except Exception as exc:
            log_failure(logger, "Update", exc)
        finally:
            self._slots.release()

    def app(self) -> web.Application:
        app = web.Application(client_max_size=MAX_BODY_BYTES)
        app.router.add_post(PATH, self.receive)
        return app

    async def finish(self) -> None:
        if self._tasks:
            await asyncio.wait(self._tasks, timeout=STOP_SECONDS)


async def serve(webhook: Webhook, stop: asyncio.Event, port: int = PORT) -> None:
    # Addresses of Telegram in the log would be useless.
    runner = web.AppRunner(webhook.app(), access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "0.0.0.0", port).start()
        logger.info("Waiting for updates from Telegram")
        await stop.wait()
    finally:
        await runner.cleanup()
        await webhook.finish()
