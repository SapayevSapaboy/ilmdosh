"""What every handler receives: services, the user and texts in the language of the user."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from aiogram import BaseMiddleware
from aiogram.dispatcher.flags import get_flag
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.bot import keyboards
from app.i18n import translate
from app.services.access import AccessService
from app.services.catalog import CatalogService
from app.services.checks import CheckService, CheckView
from app.services.fixes import FixService
from app.services.limits import MessageLimit
from app.services.orders import OrderService
from app.services.payments import PaymentProvider, PaymentService
from app.services.plans import PlanService
from app.services.users import UserService

# Handlers that work before the student has agreed to the terms.
PUBLIC = {"public": True}


@dataclass(frozen=True)
class Services:
    users: UserService
    catalog: CatalogService
    checks: CheckService
    orders: OrderService
    fixes: FixService
    payments: PaymentService
    admin_id: int | None = None
    providers: dict[str, PaymentProvider] = field(default_factory=dict)
    # Only the administrator can buy while payments are being tested.
    payment_test_mode: bool = True
    # Where a payment page returns the student.
    bot_link: str = ""
    # None while there is no key of an AI provider.
    plans: PlanService | None = None
    access: AccessService | None = None
    # Messages to the team; None turns the button off.
    support: MessageLimit | None = None

    def price_for(self, view: CheckView) -> int | None:
        """The price of the fixed file, or None when it is not offered to this student."""
        allowed = not self.payment_test_mode or view.telegram_id == self.admin_id
        if self.providers and allowed and self.orders.offered(view):
            return self.orders.tariff.price
        return None


class Texts:
    def __init__(self, lang: str) -> None:
        self.lang = lang

    def __call__(self, key: str, **params) -> str:
        return translate(key, self.lang).format(**params)


class UserMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: Message | CallbackQuery,
        data: dict[str, Any],
    ) -> Any:
        if event.from_user is None:
            return None
        services: Services = data["services"]
        sender = event.from_user
        user = await services.users.get(sender.id, sender.language_code, sender.username)
        if not user.consented and not get_flag(data, "public"):
            message = event if isinstance(event, Message) else event.message
            if isinstance(event, CallbackQuery):
                await event.answer()
            await message.answer(ask_language(), reply_markup=keyboards.languages())
            return None
        data["user"], data["t"] = user, Texts(user.lang)
        return await handler(event, data)


def ask_language() -> str:
    """The language is not known yet, so every one is used."""
    return "\n".join(translate("bot.choose_language", lang) for lang in keyboards.LANGUAGES)


async def edit(callback: CallbackQuery, text: str, reply_markup=None) -> None:
    """Change the message under the pressed button, or answer with a new one if it is too old."""
    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_text(text, reply_markup=reply_markup)
            return
        except TelegramBadRequest as exc:
            if "not modified" in exc.message:
                return
    await callback.message.answer(text, reply_markup=reply_markup)
