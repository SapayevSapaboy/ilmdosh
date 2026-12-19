from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AICall, Plan, Source, User
from app.models.enums import AICallStatus


class PlanRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entity: Plan | AICall) -> None:
        self._session.add(entity)
        await self._session.flush()

    async def lock_user(self, user_id: int) -> None:
        """Requests of one user are counted one after another."""
        await self._session.get_one(User, user_id, with_for_update=True)

    async def calls_since(self, user_id: int, moment: datetime) -> int:
        """Requests without an answer do not use up the limit of the student."""
        query = select(func.count()).where(
            AICall.user_id == user_id,
            AICall.created_at >= moment,
            AICall.status != AICallStatus.FAILED,
        )
        return await self._session.scalar(query)

    async def call(self, call_id: int) -> AICall:
        return await self._session.get_one(AICall, call_id)

    async def locked(self, plan_id: int) -> Plan | None:
        return await self._session.get(Plan, plan_id, with_for_update=True)

    async def get(self, plan_id: int) -> Plan | None:
        return await self._session.get(Plan, plan_id)

    async def of_user(self, user_id: int, limit: int) -> list[Plan]:
        query = select(Plan).where(Plan.user_id == user_id).order_by(Plan.id.desc()).limit(limit)
        return list(await self._session.scalars(query))

    async def sources(self, plan_id: int) -> list[Source]:
        query = select(Source).where(Source.plan_id == plan_id).order_by(Source.id)
        return list(await self._session.scalars(query))

    async def replace_sources(self, plan_id: int, sources: list[Source]) -> None:
        await self._session.execute(delete(Source).where(Source.plan_id == plan_id))
        await self.add_sources(sources)

    async def add_sources(self, sources: list[Source]) -> None:
        self._session.add_all(sources)
        await self._session.flush()

    async def remove(self, plan: Plan) -> None:
        await self._session.delete(plan)
