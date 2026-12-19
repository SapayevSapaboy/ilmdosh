from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import TemplateTrial
from app.models.enums import CheckStatus


class TrialRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, trial: TemplateTrial) -> None:
        self._session.add(trial)
        await self._session.flush()

    async def get(self, trial_id: int) -> TemplateTrial | None:
        return await self._session.get(TemplateTrial, trial_id)

    async def locked(self, trial_id: int) -> TemplateTrial | None:
        return await self._session.get(
            TemplateTrial, trial_id, with_for_update=True, populate_existing=True
        )

    async def waiting(self, status: CheckStatus, moment: datetime) -> list[int]:
        """Trials that have been in this status since the moment or longer."""
        since = func.coalesce(TemplateTrial.started_at, TemplateTrial.created_at)
        query = select(TemplateTrial.id).where(TemplateTrial.status == status, since < moment)
        return list(await self._session.scalars(query.order_by(TemplateTrial.id)))

    async def older_than(self, moment: datetime) -> list[TemplateTrial]:
        query = select(TemplateTrial).where(TemplateTrial.created_at < moment)
        return list(await self._session.scalars(query.with_for_update()))

    async def remove(self, trial: TemplateTrial) -> None:
        await self._session.delete(trial)
