"""Updates are accepted only from Telegram, and a busy bot loses none of them."""

import asyncio
import os
import signal
from types import SimpleNamespace

from aiogram import Bot, Dispatcher, Router
from aiohttp.test_utils import TestClient, TestServer
from pydantic import SecretStr

from app.bot.main import receive_updates
from app.bot.webhook import PATH, STOP_SECONDS, Webhook
from tests.fakes import FakeTelegram

SECRET = "right-secret"
UPDATE = {
    "update_id": 1,
    "message": {
        "message_id": 1,
        "date": 0,
        "chat": {"id": 7, "type": "private"},
        "from": {"id": 7, "is_bot": False, "first_name": "T"},
        "text": "salom",
    },
}


def webhook(handler, at_once: int = 5) -> Webhook:
    dispatcher, router = Dispatcher(), Router()
    router.message.register(handler)
    dispatcher.include_router(router)
    return Webhook(Bot("42:TEST"), dispatcher, SECRET, at_once)


def post(client, secret: str | None = SECRET, **options):
    headers = {"X-Telegram-Bot-Api-Secret-Token": secret} if secret is not None else {}
    return client.post(PATH, headers=headers, **(options or {"json": UPDATE}))


async def test_only_telegram_is_heard():
    heard = []

    async def handler(message):
        heard.append(message.text)

    hook = webhook(handler)
    async with TestClient(TestServer(hook.app())) as client:
        for secret in (None, "", "wrong", SECRET + "x", "ключ"):
            assert (await post(client, secret)).status == 401
        assert (await post(client, data=b"\xff{")).status == 400
        assert (await client.get(PATH)).status == 405
        assert heard == []
        assert (await post(client)).status == 200
        await hook.finish()
    assert heard == ["salom"]


async def test_slow_work_is_answered_at_once_and_finished_before_the_end():
    release, done = asyncio.Event(), []

    async def handler(message):
        await release.wait()
        done.append(message.text)

    hook = webhook(handler, at_once=2)
    async with TestClient(TestServer(hook.app())) as client:
        async with asyncio.timeout(5):
            assert [(await post(client)).status for _ in range(2)] == [200, 200]
        third = asyncio.create_task(post(client))
        await asyncio.sleep(0.2)
        assert not third.done() and done == []
        release.set()
        assert (await third).status == 200
        await hook.finish()
    assert done == ["salom"] * 3


async def test_error_does_not_stop_the_bot(caplog):
    async def handler(message):
        raise ValueError(message.text)

    hook = webhook(handler, at_once=1)
    async with TestClient(TestServer(hook.app())) as client:
        for _ in range(3):
            assert (await post(client)).status == 200
        await hook.finish()
    ours = [r.getMessage() for r in caplog.records if r.name == "app.bot.webhook"]
    assert len(ours) == 3 and "ValueError" in ours[0] and "salom" not in ours[0]


async def test_computer_finishes_what_has_begun_before_it_stops():
    class Polling:
        async def start_polling(self, bot, **options):
            self.options = options

    polling = Polling()
    await receive_updates(
        Bot("42:TEST", session=FakeTelegram()), polling, SimpleNamespace(domain=None)
    )
    assert polling.options["tasks_shutdown_timeout"] == STOP_SECONDS


async def test_server_tells_telegram_its_address_and_stops_when_asked():
    telegram, dispatcher, router = FakeTelegram(), Dispatcher(), Router()
    router.message.register(lambda message: None)
    dispatcher.include_router(router)
    settings = SimpleNamespace(domain="bot.example.uz", webhook_secret=SecretStr(SECRET))
    running = asyncio.create_task(
        receive_updates(Bot("42:TEST", session=telegram), dispatcher, settings)
    )
    for _ in range(100):
        await asyncio.sleep(0.02)
        if telegram.sent:
            break
    [method] = telegram.sent
    assert method.url == f"https://bot.example.uz{PATH}" and method.secret_token == SECRET
    assert method.allowed_updates == ["message"]
    await asyncio.sleep(0.2)
    assert not running.done()
    os.kill(os.getpid(), signal.SIGTERM)
    async with asyncio.timeout(5):
        await running
