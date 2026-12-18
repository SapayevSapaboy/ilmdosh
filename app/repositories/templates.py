from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Template, University
from app.models.enums import TemplateStatus


class TemplateRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entity: Template | University) -> None:
        self._session.add(entity)
        await self._session.flush()

    async def flush(self) -> None:
        await self._session.flush()

    async def get(self, template_id: int) -> Template | None:
        return await self._session.get(Template, template_id)

    async def find_university(self, name: str) -> University | None:
        return await self._session.scalar(select(University).where(University.name == name))

    async def latest(
        self, university_id: int | None, faculty: str | None, lang: str
    ) -> Template | None:
        query = self._scope(university_id, faculty, lang).order_by(Template.version.desc())
        return await self._session.scalar(query.limit(1))

    async def approved(
        self, university_id: int | None, faculty: str | None, lang: str
    ) -> Template | None:
        query = self._scope(university_id, faculty, lang)
        return await self._session.scalar(query.where(Template.status == TemplateStatus.APPROVED))

    @staticmethod
    def _scope(university_id: int | None, faculty: str | None, lang: str):
        return select(Template).where(
            Template.university_id.is_not_distinct_from(university_id),
            Template.faculty.is_not_distinct_from(faculty),
            Template.lang == lang,
        )
