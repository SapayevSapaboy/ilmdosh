import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.base import BaseEventIsolation, BaseStorage
from aiogram.fsm.storage.redis import RedisEventIsolation, RedisStorage
from arq import create_pool

from app.bot.context import Services
from app.bot.handlers import build_router
from app.bot.heartbeat import beat
from app.bot.progress import ProgressNotifier
from app.config import get_settings
from app.db import create_engine, create_sessions
from app.queue import ArqCheckQueue, redis_settings
from app.repositories.limits import LimitRepository
from app.services.catalog import CatalogService
from app.services.checks import CheckService
from app.services.limits import DailyLimit
from app.services.users import UserService
from app.storage import S3Storage

# A dialogue that is left unfinished is forgotten after this time.
STATE_SECONDS = 14 * 24 * 3600
# Longer than a download may take.
LOCK_SECONDS = 240
MAX_UPDATES_AT_ONCE = 30


def build_dispatcher(
    storage: BaseStorage, isolation: BaseEventIsolation | None, services: Services
) -> Dispatcher:
    # Isolation: updates of one student are handled one after another.
    dispatcher = Dispatcher(storage=storage, events_isolation=isolation, services=services)
    dispatcher.include_router(build_router())
    return dispatcher


async def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    engine = create_engine(settings.database_url)
    redis = await create_pool(redis_settings(settings))
    sessions, files = create_sessions(engine), S3Storage(settings)
    checks = CheckService(sessions, files, ArqCheckQueue(redis), DailyLimit(LimitRepository(redis)))
    services = Services(
        users=UserService(sessions, files),
        catalog=CatalogService(sessions, settings.use_draft_templates),
        checks=checks,
        admin_id=settings.admin_telegram_id,
    )
    dispatcher = build_dispatcher(
        RedisStorage(redis, state_ttl=STATE_SECONDS, data_ttl=STATE_SECONDS),
        RedisEventIsolation(redis, lock_kwargs={"timeout": LOCK_SECONDS}),
        services,
    )
    try:
        async with Bot(settings.bot_token.get_secret_value()) as bot:
            await bot.get_me()  # Fail fast on a rejected token.
            tasks = [
                asyncio.create_task(beat()),
                asyncio.create_task(ProgressNotifier(bot, checks).run()),
            ]
            try:
                await dispatcher.start_polling(bot, tasks_concurrency_limit=MAX_UPDATES_AT_ONCE)
            finally:
                for task in tasks:
                    task.cancel()
    finally:
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
