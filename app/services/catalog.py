"""What the student chooses before sending a file."""

from dataclasses import dataclass

from app.db import Sessions
from app.models import Template
from app.models.enums import TemplateStatus
from app.repositories.templates import TemplateRepository
from app.services.reports import TemplateSource
from app.services.templates import TemplateError, TemplateService
from app.services.universities import Named, search
from docengine.template import Lang, TemplateConfig


@dataclass(frozen=True)
class Choice:
    template_id: int
    source: TemplateSource


@dataclass(frozen=True)
class Layout:
    config: TemplateConfig
    # None: the university is not chosen or has no template yet.
    source: TemplateSource | None


class CatalogService:
    def __init__(self, sessions: Sessions, use_drafts: bool) -> None:
        self._sessions = sessions
        self._use_drafts = use_drafts

    async def search(self, query: str) -> list[Named]:
        async with self._sessions() as session:
            found = await TemplateRepository(session).active_universities()
        return search(query, [Named(u.id, u.name) for u in found])

    async def university(self, university_id: int) -> Named | None:
        async with self._sessions() as session:
            found = await TemplateRepository(session).university(university_id)
        return Named(found.id, found.name) if found and found.is_active else None

    async def faculties(self, university_id: int) -> list[str]:
        async with self._sessions() as session:
            return await self._templates(session).faculties(university_id)

    async def languages(self, university_id: int | None) -> list[Lang]:
        async with self._sessions() as session:
            return await self._templates(session).languages(university_id)

    async def university_matters(self) -> bool:
        async with self._sessions() as session:
            return await self._templates(session).university_matters()

    async def choose(
        self, university_id: int | None, faculty: str | None, lang: Lang
    ) -> Choice | None:
        """The template for the check, or None when there is nothing to check against."""
        async with self._sessions() as session:
            try:
                found = await self._templates(session).resolve(university_id, faculty, lang)
            except TemplateError:
                return None
            repository = TemplateRepository(session)
            return Choice(found.template.id, await source_of(found.template, repository))

    async def layout(self, university_id: int | None, lang: Lang) -> Layout:
        """How a new document of a student should look."""
        async with self._sessions() as session:
            try:
                found = await self._templates(session).resolve(university_id, None, lang)
            except TemplateError:
                return Layout(TemplateConfig(), None)
            source = await source_of(found.template, TemplateRepository(session))
            return Layout(found.config, None if source.common else source)

    def _templates(self, session) -> TemplateService:
        return TemplateService(TemplateRepository(session), self._use_drafts)


async def source_of(template: Template, repository: TemplateRepository) -> TemplateSource:
    university = None
    if template.university_id is not None:
        university = await repository.university(template.university_id)
    return TemplateSource(
        university=university.name if university else "",
        name=template.source_name,
        date=template.source_date,
        approved=template.status != TemplateStatus.DRAFT,
        common=university is None,
    )
