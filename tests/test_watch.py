"""The administrator hears that the worker or the engine has stopped, and nobody floods the bot."""

import asyncio
from collections import Counter

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramNetworkError
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.methods import SendMessage, SetMyCommands

from app.bot.flood import FairIsolation, TooManyUpdates
from app.bot.main import COMMANDS, show_commands
from app.bot.watch import FAILURES, Watch
from app.config import load_settings
from app.i18n import translate
from app.repositories.health import ENGINE_KEY, WORKER_KEY, HealthRepository
from app.services.health import HealthService, all_probes
from tests.fakes import FakeTelegram, open_redis

ADMIN = 99


class Health:
    def __init__(self) -> None:
        self.down: set[str] = set()

    async def check(self) -> dict[str, bool]:
        names = ("database", "redis", "storage", "worker", "engine")
        return {name: name not in self.down for name in names}


def watch() -> tuple[Watch, Health, FakeTelegram]:
    telegram, health = FakeTelegram(), Health()
    return Watch(Bot("42:TEST", session=telegram), health, ADMIN), health, telegram


async def test_failure_is_told_once_and_so_is_the_end():
    w, health, telegram = watch()
    health.down = {"worker", "engine"}
    for _ in range(FAILURES - 1):
        await w.tick()
    assert telegram.sent == []
    for _ in range(5):
        await w.tick()
    [message] = telegram.sent
    assert message.chat_id == ADMIN and translate("service.worker") in message.text
    # The worker tells about the engine, so nothing is known about it.
    assert translate("service.engine") not in message.text

    health.down = {"engine"}
    await w.tick()
    assert translate("service.engine") in telegram.sent[-1].text
    health.down = set()
    for _ in range(3):
        await w.tick()
    assert [m.text for m in telegram.sent[2:]] == [translate("admin.works_again")]


async def test_restart_is_not_a_failure():
    w, health, telegram = watch()
    for _ in range(5):
        health.down = {"worker"}
        await w.tick()
        health.down = set()
        await w.tick()
    assert telegram.sent == []


async def test_notice_that_was_not_sent_is_repeated():
    w, health, telegram = watch()
    health.down = {"worker"}
    method = SendMessage(chat_id=ADMIN, text="x")
    telegram.fail_on = {SendMessage: TelegramNetworkError(method, "down")}
    for _ in range(FAILURES - 1):
        await w.tick()
    with pytest.raises(TelegramNetworkError):
        await w.tick()
    telegram.fail_on = {}
    await w.tick()
    assert len(telegram.sent) == 1


async def test_signs_of_life_are_read_from_redis():
    settings = load_settings()
    redis = open_redis(settings)
    try:
        await redis.flushdb()
        probes = all_probes(HealthRepository(settings, None, redis))
        service = HealthService(probes)
        signs = ("worker", "engine")
        assert await service.check(signs) == {"worker": False, "engine": False}
        await redis.set(WORKER_KEY, "j_complete=1")
        assert await service.check(signs) == {"worker": True, "engine": False}
        await redis.set(ENGINE_KEY, 1)
        assert await service.check(signs) == {"worker": True, "engine": True}
    finally:
        await redis.flushdb()
        await redis.aclose()


async def test_one_student_takes_only_a_few_places():
    isolation, release = FairIsolation(SimpleEventIsolation(), limit=3), asyncio.Event()
    loud, quiet = (StorageKey(bot_id=1, chat_id=i, user_id=i) for i in (1, 2))
    seen = Counter()

    async def update(key) -> None:
        try:
            async with isolation.lock(key):
                await release.wait()
                seen[key] += 1
        except TooManyUpdates:
            seen["dropped"] += 1

    tasks = [asyncio.create_task(update(key)) for key in [loud] * 100 + [quiet]]
    await asyncio.sleep(0.05)
    assert seen == {"dropped": 97}
    release.set()
    await asyncio.gather(*tasks)
    assert seen == {"dropped": 97, loud: 3, quiet: 1}
    # The places are free again, and nothing is remembered about the student.
    await update(loud)
    assert seen[loud] == 4 and not isolation._present


async def test_commands_are_shown_in_both_languages():
    telegram = FakeTelegram()
    bot = Bot("42:TEST", session=telegram)
    await show_commands(bot)
    assert [m.language_code for m in telegram.sent] == [None, "ru"]
    assert [c.command for c in telegram.sent[0].commands] == list(COMMANDS)
    method = SetMyCommands(commands=[])
    telegram.fail_on = {SetMyCommands: TelegramNetworkError(method, "down")}
    await show_commands(bot)  # The bot starts without the list too.
