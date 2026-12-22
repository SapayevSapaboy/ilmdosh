from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models import Template, University
from app.models.enums import TemplateStatus, UniversityType
from app.repositories.templates import TemplateRepository
from docengine.template import Lang, TemplateConfig, merge_templates


class TemplateError(Exception):
    """A template operation is not allowed."""


class UniversityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    region: str | None = None
    type: UniversityType


class TemplateInput(BaseModel):
    """Template file content. Without a university it is the common template."""

    model_config = ConfigDict(extra="forbid")

    university: UniversityInput | None = None
    faculty: str | None = None
    lang: Lang
    source_name: str | None = None
    source_date: date | None = None
    config: TemplateConfig

    @model_validator(mode="after")
    def _faculty_needs_university(self) -> "TemplateInput":
        if self.faculty and not self.university:
            raise ValueError("faculty requires a university")
        return self


@dataclass(frozen=True)
class ResolvedTemplate:
    config: TemplateConfig
    # The most specific template: its source is shown to the student.
    template: Template


class TemplateService:
    def __init__(self, repository: TemplateRepository, use_drafts: bool = False) -> None:
        self._repository = repository
        self._use_drafts = use_drafts

    async def save(self, data: TemplateInput) -> Template:
        """Update the latest draft, or add a new version if the latest one is final."""
        university_id = await self._university_id(data.university)
        values = {
            "config": data.config.to_json(),
            "source_name": data.source_name,
            "source_date": data.source_date,
        }
        latest = await self._repository.latest(university_id, data.faculty, data.lang)
        if latest and all(getattr(latest, name) == value for name, value in values.items()):
            return latest
        if latest and latest.status == TemplateStatus.DRAFT:
            for name, value in values.items():
                setattr(latest, name, value)
            await self._repository.flush()
            return latest
        template = Template(
            university_id=university_id,
            faculty=data.faculty,
            lang=data.lang,
            version=latest.version + 1 if latest else 1,
            status=TemplateStatus.DRAFT,
            **values,
        )
        await self._repository.add(template)
        return template

    async def approve(self, template_id: int) -> Template:
        """Approve a draft and archive the version it replaces."""
        template = await self._repository.get(template_id)
        if template is None:
            raise TemplateError("template not found")
        if template.status == TemplateStatus.APPROVED:
            return template
        if template.status != TemplateStatus.DRAFT:
            raise TemplateError("only a draft can be approved")
        if not (template.source_name or "").strip() or template.source_date is None:
            raise TemplateError("source_name and source_date are required for approval")
        previous = await self._repository.approved(
            template.university_id, template.faculty, template.lang
        )
        if previous:
            previous.status = TemplateStatus.ARCHIVED
            await self._repository.flush()
        template.status = TemplateStatus.APPROVED
        await self._repository.flush()
        return template

    async def resolve(
        self, university_id: int | None, faculty: str | None, lang: Lang
    ) -> ResolvedTemplate:
        """Merge approved templates: faculty over university over common.

        When drafts are allowed, a draft stands in for an approved version that does not exist.
        """
        scopes = _scopes(university_id, faculty)
        found = [t for s in scopes if (t := await self._usable(*s, lang))]
        if not found:
            raise TemplateError("no approved template")
        return _merged(found)

    async def resolve_chosen(self, template_id: int) -> ResolvedTemplate:
        """The template the student has chosen, even if a newer version has appeared since."""
        template = await self._repository.get(template_id)
        if template is None:
            raise TemplateError("template not found")
        general = _scopes(template.university_id, template.faculty)[:-1]
        found = [t for s in general if (t := await self._usable(*s, template.lang))]
        return _merged([*found, template])

    async def languages(self, university_id: int | None) -> list[Lang]:
        found = await self._repository.languages(university_id, self._statuses)
        return [lang for lang in Lang if lang in found]

    async def faculties(self, university_id: int) -> list[str]:
        return await self._repository.faculties(university_id, self._statuses)

    async def university_matters(self) -> bool:
        """Whether any university asks for something else than the common requirement."""
        common = {
            lang: (await self.resolve(None, None, lang)).config
            for lang in await self.languages(None)
        }
        if not common:
            return True
        for university_id, faculty, lang in await self._repository.own_scopes(self._statuses):
            own = await self.resolve(university_id, faculty, Lang(lang))
            if own.config != common.get(lang):
                return True
        return False

    @property
    def _statuses(self) -> list[TemplateStatus]:
        drafts = [TemplateStatus.DRAFT] if self._use_drafts else []
        return [TemplateStatus.APPROVED, *drafts]

    async def _usable(
        self, university_id: int | None, faculty: str | None, lang: str
    ) -> Template | None:
        approved = await self._repository.approved(university_id, faculty, lang)
        if approved or not self._use_drafts:
            return approved
        return await self._repository.draft(university_id, faculty, lang)

    async def _university_id(self, data: UniversityInput | None) -> int | None:
        if data is None:
            return None
        university = await self._repository.find_university(data.name)
        if university is None:
            university = University(name=data.name, region=data.region, type=data.type)
            await self._repository.add(university)
        return university.id


def _scopes(university_id: int | None, faculty: str | None) -> list[tuple[int | None, str | None]]:
    """From the most general to the most specific."""
    scopes: list[tuple[int | None, str | None]] = [(None, None)]
    if university_id is not None:
        scopes.append((university_id, None))
        if faculty is not None:
            scopes.append((university_id, faculty))
    return scopes


def _merged(templates: list[Template]) -> ResolvedTemplate:
    configs = [TemplateConfig.model_validate(t.config) for t in templates]
    return ResolvedTemplate(config=merge_templates(*configs), template=templates[-1])
