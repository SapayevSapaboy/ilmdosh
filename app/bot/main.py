import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.base import BaseEventIsolation, BaseStorage
from aiogram.fsm.storage.redis import RedisEventIsolation, RedisStorage
from arq import ArqRedis, create_pool
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai_settings import load_ai_settings
from app.bot.context import Services
from app.bot.handlers import build_router
from app.bot.heartbeat import beat
from app.bot.progress import FixNotifier, NoticeNotifier, ProgressNotifier
from app.config import Settings, get_settings
from app.db import create_engine, create_sessions
from app.queue import ArqWorkQueue, redis_settings
from app.repositories.limits import LimitRepository
from app.services.access import AccessService
from app.services.ai import build_provider
from app.services.catalog import CatalogService
from app.services.checks import CheckService
from app.services.fixes import FixService
from app.services.limits import DailyLimit
from app.services.notices import NoticeService
from app.services.orders import OrderService
from app.services.payments import PaymentService, build_providers
from app.services.plans import PlanService, build_plans
from app.services.users import UserService
from app.storage import S3Storage
from app.tariffs import load_tariffs

# A dialogue that is left unfinished is forgotten after this time.
STATE_SECONDS = 14 * 24 * 3600
# Longer than a download, or an answer of the AI with a search of sources, may take.
LOCK_SECONDS = 300
MAX_UPDATES_AT_ONCE = 30


def build_dispatcher(
    storage: BaseStorage, isolation: BaseEventIsolation | None, services: Services
) -> Dispatcher:
    # Isolation: updates of one student are handled one after another.
    dispatcher = Dispatcher(storage=storage, events_isolation=isolation, services=services)
    dispatcher.include_router(build_router())
    return dispatcher


def build_assistant(settings: Settings, engine: AsyncEngine) -> PlanService | None:
    """None while the key is not set."""
    ai_settings, key = load_ai_settings(), settings.ai_api_key
    provider = build_provider(ai_settings, key.get_secret_value() if key else None)
    if provider is None:
        return None
    return build_plans(settings, ai_settings, create_sessions(engine), provider)


def build_services(
    settings: Settings, engine: AsyncEngine, redis: ArqRedis, bot_link: str
) -> Services:
    sessions, files, tariffs = create_sessions(engine), S3Storage(settings), load_tariffs()
    queue = ArqWorkQueue(redis)
    checks = CheckService(sessions, files, queue, DailyLimit(LimitRepository(redis)))
    payments = PaymentService(sessions, queue, tariffs)
    return Services(
        users=UserService(sessions, files),
        catalog=CatalogService(sessions, settings.use_draft_templates),
        checks=checks,
        orders=OrderService(sessions, tariffs),
        fixes=FixService(sessions, files, queue, checks),
        payments=payments,
        admin_id=settings.admin_telegram_id,
        providers=build_providers(settings, payments, tariffs),
        payment_test_mode=settings.payment_test_mode,
        bot_link=bot_link,
        plans=build_assistant(settings, engine),
        access=AccessService(sessions, files),
    )


async def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    # Their messages hold full addresses: keywords of a student and keys.
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    engine = create_engine(settings.database_url)
    redis = await create_pool(redis_settings(settings))
    try:
        async with Bot(settings.bot_token.get_secret_value()) as bot:
            me = await bot.get_me()  # Also fails fast on a rejected token.
            services = build_services(settings, engine, redis, f"https://t.me/{me.username}")
            dispatcher = build_dispatcher(
                RedisStorage(redis, state_ttl=STATE_SECONDS, data_ttl=STATE_SECONDS),
                RedisEventIsolation(redis, lock_kwargs={"timeout": LOCK_SECONDS}),
                services,
            )
            notices = NoticeService(create_sessions(engine))
            notifiers = [
                ProgressNotifier(bot, services),
                FixNotifier(bot, services),
                NoticeNotifier(bot, notices, settings.admin_telegram_id),
            ]
            tasks = [asyncio.create_task(work) for work in (beat(), *(n.run() for n in notifiers))]
            try:
                await dispatcher.start_polling(bot, tasks_concurrency_limit=MAX_UPDATES_AT_ONCE)
            finally:
                for task in tasks:
                    task.cancel()
                if services.plans:
                    await services.plans.close()
    finally:
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
