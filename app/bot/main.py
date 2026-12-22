import asyncio
import logging
import signal

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.base import BaseEventIsolation, BaseStorage
from aiogram.fsm.storage.redis import RedisEventIsolation, RedisStorage
from aiogram.types import BotCommand
from arq import ArqRedis, create_pool
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai_settings import load_ai_settings
from app.bot.context import Services
from app.bot.flood import FairIsolation
from app.bot.handlers import build_router
from app.bot.heartbeat import beat
from app.bot.progress import FixNotifier, NoticeNotifier, ProgressNotifier
from app.bot.report import DailyReporter
from app.bot.watch import Watch
from app.bot.webhook import PATH, STOP_SECONDS, Webhook, serve
from app.config import BotSettings, Settings, get_bot_settings
from app.db import create_engine, create_sessions
from app.errors import SentrySender, collect, keep_shipping
from app.i18n import translate
from app.logs import log_failure, setup_logging
from app.queue import ArqWorkQueue, redis_settings
from app.repositories.health import HealthRepository
from app.repositories.limits import LimitRepository
from app.services.access import AccessService
from app.services.ai import build_provider
from app.services.catalog import CatalogService
from app.services.checks import CheckService
from app.services.daily import DailyReportService
from app.services.fixes import FixService
from app.services.health import HealthService, all_probes
from app.services.limits import DailyLimit, MessageLimit
from app.services.notices import NoticeService
from app.services.orders import OrderService
from app.services.payments import PaymentService, build_providers
from app.services.plans import PlanService, build_plans
from app.services.users import UserService
from app.storage import open_storage
from app.tariffs import load_tariffs

# A dialogue that is left unfinished is forgotten after this time.
STATE_SECONDS = 14 * 24 * 3600
# Longer than a download, or an answer of the AI with a search of sources, may take.
LOCK_SECONDS = 300
# A student who waits for the AI takes a place for minutes, and the others must not notice it.
MAX_UPDATES_AT_ONCE = 100
COMMANDS = ("start", "help", "cancel")

logger = logging.getLogger(__name__)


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
    sessions, files, tariffs = create_sessions(engine), open_storage(settings), load_tariffs()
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
        support=MessageLimit(LimitRepository(redis)),
    )


async def show_commands(bot: Bot) -> None:
    """The list behind the "/" button. Uzbek is shown to everybody whose language is not known."""
    try:
        for lang, code in (("uz", None), ("ru", "ru")):
            commands = [
                BotCommand(command=name, description=translate(f"command.{name}", lang))
                for name in COMMANDS
            ]
            await bot.set_my_commands(commands, language_code=code)
    except TelegramAPIError as exc:
        # The bot works without it.
        log_failure(logger, "The list of commands", exc)


async def receive_updates(bot: Bot, dispatcher: Dispatcher, settings: BotSettings) -> None:
    if settings.domain is None:
        # An address that was set before would not let the bot ask for updates.
        await bot.delete_webhook()
        await dispatcher.start_polling(
            bot, tasks_concurrency_limit=MAX_UPDATES_AT_ONCE, tasks_shutdown_timeout=STOP_SECONDS
        )
        return
    stop, secret = asyncio.Event(), settings.webhook_secret.get_secret_value()
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)
    await bot.set_webhook(
        f"https://{settings.domain}{PATH}",
        secret_token=secret,
        allowed_updates=dispatcher.resolve_used_update_types(),
    )
    await serve(Webhook(bot, dispatcher, secret, MAX_UPDATES_AT_ONCE), stop)


async def main() -> None:
    settings = get_bot_settings()
    setup_logging(settings.log_level)
    errors = collect("bot")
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
                FairIsolation(RedisEventIsolation(redis, lock_kwargs={"timeout": LOCK_SECONDS})),
                services,
            )
            notices = NoticeService(create_sessions(engine))
            notifiers = [
                ProgressNotifier(bot, services),
                FixNotifier(bot, services),
                NoticeNotifier(bot, notices, settings.admin_telegram_id),
            ]
            await show_commands(bot)
            works = [beat(), keep_shipping(errors, redis), *(n.run() for n in notifiers)]
            if settings.sentry_dsn:
                works.append(SentrySender(settings.sentry_dsn.get_secret_value()).run(redis))
            if settings.admin_telegram_id is not None:
                health = HealthService(all_probes(HealthRepository(settings, engine, redis)))
                works.append(Watch(bot, health, settings.admin_telegram_id).run())
                daily = DailyReportService(create_sessions(engine), LimitRepository(redis))
                works.append(DailyReporter(bot, daily, settings.admin_telegram_id).run())
            tasks = [asyncio.create_task(work) for work in works]
            try:
                await receive_updates(bot, dispatcher, settings)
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
