from datetime import datetime

from sqlalchemy import func, or_, select, update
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

    async def language(self, telegram_id: int) -> str | None:
        return await self._session.scalar(select(User.lang).where(User.telegram_id == telegram_id))

    async def set_left(self, telegram_id: int, moment: datetime | None) -> None:
        """The first moment of leaving is kept until the student comes back."""
        query = update(User).where(User.telegram_id == telegram_id)
        if moment is not None:
            query = query.where(User.left_at.is_(None))
        await self._session.execute(query.values(left_at=moment))

    async def get(self, user_id: int) -> User:
        return await self._session.get_one(User, user_id)

    async def add_request(self, request: TemplateRequest) -> None:
        self._session.add(request)
        await self._session.flush()

    async def requests_since(self, user_id: int, since: datetime) -> int:
        query = select(func.count()).select_from(TemplateRequest)
        query = query.where(TemplateRequest.user_id == user_id, TemplateRequest.created_at >= since)
        return await self._session.scalar(query) or 0

    async def outdated_requests(self, closed: datetime, sent: datetime) -> list[TemplateRequest]:
        """Requests with a document, closed or sent before the given moments."""
        query = select(TemplateRequest).where(
            TemplateRequest.file_key.is_not(None),
            or_(TemplateRequest.closed_at < closed, TemplateRequest.created_at < sent),
        )
        return list(await self._session.scalars(query.with_for_update()))

    async def save_feedback(self, user_id: int, check_id: int, **values) -> None:
        statement = insert(Feedback).values(user_id=user_id, check_id=check_id, **values)
        await self._session.execute(
            statement.on_conflict_do_update(index_elements=["check_id"], set_=values)
        )
