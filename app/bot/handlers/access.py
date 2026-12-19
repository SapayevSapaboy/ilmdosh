"""The student allows the administrator to open a work, refuses, or takes the permission back."""

from aiogram import Router
from aiogram.types import CallbackQuery

from app.bot import keyboards
from app.bot.context import Services, Texts, edit
from app.bot.keyboards import AccessButton
from app.models.enums import AccessStatus
from app.services.access import ACCESS_TIME
from app.services.users import UserView

router = Router()


@router.callback_query(AccessButton.filter())
async def answer(
    callback: CallbackQuery,
    callback_data: AccessButton,
    user: UserView,
    t: Texts,
    services: Services,
) -> None:
    status = await services.access.answer(callback_data.id, user.id, callback_data.allow)
    await callback.answer()
    if status is None:
        await edit(callback, t("bot.access_gone"))
    elif status == AccessStatus.ALLOWED:
        markup = keyboards.revoke_access(callback_data.id, t.lang)
        await edit(callback, t("bot.access_allowed", days=ACCESS_TIME.days), markup)
    else:
        await edit(callback, t("bot.access_denied"))
