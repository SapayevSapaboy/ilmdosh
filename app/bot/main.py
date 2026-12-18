import asyncio
import logging

from aiogram import Bot, Dispatcher

from app.bot.handlers import router
from app.bot.heartbeat import beat
from app.config import get_settings


async def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    async with Bot(settings.bot_token.get_secret_value()) as bot:
        await bot.get_me()  # Fail fast on a rejected token.
        heartbeat = asyncio.create_task(beat())
        try:
            await dispatcher.start_polling(bot)
        finally:
            heartbeat.cancel()


if __name__ == "__main__":
    asyncio.run(main())
