from sqlalchemy import or_, select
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

    async def draft(
        self, university_id: int | None, faculty: str | None, lang: str
    ) -> Template | None:
        query = self._scope(university_id, faculty, lang).order_by(Template.version.desc())
        query = query.where(Template.status == TemplateStatus.DRAFT)
        return await self._session.scalar(query.limit(1))

    async def university(self, university_id: int) -> University | None:
        return await self._session.get(University, university_id)

    async def active_universities(self) -> list[University]:
        query = select(University).where(University.is_active).order_by(University.name)
        return list(await self._session.scalars(query))

    async def languages(
        self, university_id: int | None, statuses: list[TemplateStatus]
    ) -> set[str]:
        """Languages of the university and of the common templates."""
        scope = or_(Template.university_id.is_(None), Template.university_id == university_id)
        query = select(Template.lang).where(scope, Template.status.in_(statuses)).distinct()
        return set(await self._session.scalars(query))

    async def own_scopes(self, statuses: list[TemplateStatus]) -> list[tuple[int, str | None, str]]:
        """University, faculty and language of the templates that are not common."""
        query = (
            select(Template.university_id, Template.faculty, Template.lang)
            .join(University, University.id == Template.university_id)
            .where(University.is_active, Template.status.in_(statuses))
            .distinct()
        )
        return [tuple(row) for row in await self._session.execute(query)]

    async def faculties(self, university_id: int, statuses: list[TemplateStatus]) -> list[str]:
        query = (
            select(Template.faculty)
            .where(
                Template.university_id == university_id,
                Template.faculty.is_not(None),
                Template.status.in_(statuses),
            )
            .distinct()
            .order_by(Template.faculty)
        )
        return list(await self._session.scalars(query))

    @staticmethod
    def _scope(university_id: int | None, faculty: str | None, lang: str):
        return select(Template).where(
            Template.university_id.is_not_distinct_from(university_id),
            Template.faculty.is_not_distinct_from(faculty),
            Template.lang == lang,
        )
