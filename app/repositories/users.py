from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Feedback, TemplateRequest, User


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_or_create(self, telegram_id: int, lang: str) -> User:
        query = select(User).where(User.telegram_id == telegram_id)
        if user := await self._session.scalar(query):
            return user
        values = {"telegram_id": telegram_id, "lang": lang}
        await self._session.execute(insert(User).values(values).on_conflict_do_nothing())
        return (await self._session.scalars(query)).one()

    async def get(self, user_id: int) -> User:
        return await self._session.get_one(User, user_id)

    async def add_request(self, request: TemplateRequest) -> None:
        self._session.add(request)
        await self._session.flush()

    async def requests_since(self, user_id: int, since: datetime) -> int:
        query = select(func.count()).select_from(TemplateRequest)
        query = query.where(TemplateRequest.user_id == user_id, TemplateRequest.created_at >= since)
        return await self._session.scalar(query) or 0

    async def save_feedback(self, user_id: int, check_id: int, **values) -> None:
        statement = insert(Feedback).values(user_id=user_id, check_id=check_id, **values)
        await self._session.execute(
            statement.on_conflict_do_update(index_elements=["check_id"], set_=values)
        )
