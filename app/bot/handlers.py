from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from app.i18n import translate

router = Router()


@router.message(CommandStart())
async def start(message: Message) -> None:
    lang = message.from_user.language_code if message.from_user else None
    await message.answer(translate("start.not_ready", lang))
