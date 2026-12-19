"""Universities and their requirements, edited in the panel."""

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.exc import IntegrityError

from app.db import Sessions
from app.models import Template, TemplateTrial, University
from app.models.enums import TemplateStatus, UniversityType
from app.repositories.panel import PanelRepository
from app.repositories.templates import TemplateRepository
from app.services.admin.template_form import Change, Form, FormError, compare, from_form, to_form
from app.services.audit import write_audit
from app.services.refused import Refused
from app.services.templates import TemplateInput, TemplateService, UniversityInput
from app.services.universities import Named, search, words
from docengine.template import Lang, TemplateConfig, missing_fields

# The common templates have no university.
COMMON = 0


@dataclass(frozen=True)
class UniversityRow:
    id: int
    university: University | None
    # The latest version for every faculty and language.
    templates: list[Template]


@dataclass(frozen=True)
class NewTemplate:
    """What is asked before the form of requirements is shown."""

    lang: str
    faculty: str = ""
    university_id: int | None = None
    name: str = ""
    region: str = ""
    type: str = ""
    copy_from: int | None = None


@dataclass(frozen=True)
class TemplatePage:
    template: Template
    university: University | None
    # Of the same faculty and language, the newest first.
    versions: list[Template]
    missing: list[str]
    compared_with: Template | None
    changes: list[Change]
    trials: list[TemplateTrial]
    # Changes of somebody else are noticed by it.
    state: str
    form: dict[str, list[str]] = field(default_factory=dict)

    @property
    def is_latest(self) -> bool:
        return self.template.id == self.versions[0].id


def state_of(template: Template) -> str:
    values = [
        template.id,
        template.status,
        template.config,
        template.source_name,
        str(template.source_date),
    ]
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def _latest(templates: Iterable[Template]) -> list[Template]:
    """Templates come sorted by version, so the last one of a kind stays."""
    return list({(t.faculty, t.lang): t for t in templates}.values())


class TemplatePanel:
    def __init__(self, sessions: Sessions, use_drafts: bool) -> None:
        self._sessions = sessions
        self._use_drafts = use_drafts

    async def universities(self, query: str = "") -> list[UniversityRow]:
        async with self._sessions() as session:
            repository = PanelRepository(session)
            universities = await repository.universities()
            templates = await repository.templates()
        if query.strip():
            # Short words are looked for as they are: the search of the bot needs two letters.
            named = [Named(u.id, u.name) for u in universities]
            found = {named.id: place for place, named in enumerate(search(query, named))}
            universities = [u for u in universities if u.id in found]
            universities.sort(key=lambda u: found[u.id])
        by_university: dict[int | None, list[Template]] = {}
        for template in templates:
            by_university.setdefault(template.university_id, []).append(template)
        rows = [UniversityRow(u.id, u, _latest(by_university.get(u.id, []))) for u in universities]
        if not query.strip():
            rows.insert(0, UniversityRow(COMMON, None, _latest(by_university.get(None, []))))
        return rows

    async def university(self, university_id: int) -> UniversityRow | None:
        return next((r for r in await self.universities() if r.id == university_id), None)

    async def usable(self) -> list[University]:
        """Universities whose students can check a work now."""
        async with self._sessions() as session:
            statuses = [TemplateStatus.APPROVED]
            statuses += [TemplateStatus.DRAFT] if self._use_drafts else []
            return await PanelRepository(session).universities_with(statuses)

    async def create(self, data: NewTemplate, actor: str) -> int:
        """A new draft, empty or with the requirements of another template. Returns its id.

        Raises FormError or Refused.
        """
        faculty = " ".join(data.faculty.split()) or None
        problems = {}
        if data.lang not in set(Lang):
            problems["lang"] = "choice"
        if faculty and len(faculty) > 300:
            problems["faculty"] = "long"
        if data.university_id is None:
            problems |= _university_problems(data.name, data.region, data.type)
        if problems:
            raise FormError(problems)
        async with self._sessions.begin() as session:
            panel, templates = PanelRepository(session), TemplateRepository(session)
            # Two people must not add the same university at the same time.
            await panel.lock_universities()
            if data.university_id == COMMON:
                university = None
            elif data.university_id is not None:
                university = await templates.university(data.university_id)
                if university is None:
                    raise Refused("gone")
            else:
                university = await self._new_university(data, panel, templates)
                write_audit(session, actor, "university.created", "university", university.id)
            if university is None and faculty:
                raise FormError({"faculty": "common"})
            scope = university.id if university else None
            if await templates.latest(scope, faculty, data.lang):
                raise Refused("template_exists")
            config = TemplateConfig()
            if data.copy_from is not None:
                source = await templates.get(data.copy_from)
                if source is None:
                    raise Refused("gone")
                config = TemplateConfig.model_validate(source.config)
            template = Template(
                university_id=scope,
                faculty=faculty,
                lang=data.lang,
                version=1,
                status=TemplateStatus.DRAFT,
                config=config.to_json(),
            )
            await templates.add(template)
            write_audit(session, actor, "template.created", "template", template.id)
            return template.id

    @staticmethod
    async def _new_university(
        data: NewTemplate, panel: PanelRepository, templates: TemplateRepository
    ) -> University:
        name = " ".join(data.name.split())
        # The same name in other letters or with other quotes is the same university.
        if any(words(known.name) == words(name) for known in await panel.universities()):
            raise Refused("university_exists")
        university = University(
            name=name,
            region=" ".join(data.region.split()) or None,
            type=UniversityType(data.type),
            is_active=True,
        )
        await templates.add(university)
        return university

    async def update_university(
        self, university_id: int, name: str, region: str, type_: str, active: bool, actor: str
    ) -> None:
        if problems := _university_problems(name, region, type_):
            raise FormError(problems)
        name = " ".join(name.split())
        async with self._sessions.begin() as session:
            panel = PanelRepository(session)
            await panel.lock_universities()
            for known in await panel.universities():
                if known.id != university_id and words(known.name) == words(name):
                    raise Refused("university_exists")
            university = await TemplateRepository(session).university(university_id)
            if university is None:
                raise Refused("gone")
            university.name, university.region = name, " ".join(region.split()) or None
            university.type, university.is_active = UniversityType(type_), active
            write_audit(session, actor, "university.changed", "university", university_id)

    async def page(self, template_id: int, compare_with: int | None = None) -> TemplatePage | None:
        async with self._sessions() as session:
            repository, panel = TemplateRepository(session), PanelRepository(session)
            template = await repository.get(template_id)
            if template is None:
                return None
            university = None
            if template.university_id is not None:
                university = await repository.university(template.university_id)
            versions = await panel.versions(template)
            trials = await panel.trials(template_id)
        older = [v for v in versions if v.version < template.version]
        other = next((v for v in versions if v.id == compare_with), older[0] if older else None)
        if other is not None and other.id == template.id:
            other = None
        config = TemplateConfig.model_validate(template.config)
        changes = []
        if other is not None:
            changes = _source_changes(other, template)
            changes += compare(TemplateConfig.model_validate(other.config), config)
        return TemplatePage(
            template=template,
            university=university,
            versions=versions,
            missing=missing_fields(config, Lang(template.lang)),
            compared_with=other,
            changes=changes,
            trials=trials,
            state=state_of(template),
            form=to_form(config)
            | {
                "source_name": [template.source_name or ""],
                "source_date": [str(template.source_date or "")],
            },
        )

    async def save(self, template_id: int, state: str, form: Form, actor: str) -> int:
        """Returns the id of the draft. Raises FormError or Refused."""
        source_name = " ".join((form.get("source_name") or [""])[0].split()) or None
        problems, source_date = {}, None
        if text := (form.get("source_date") or [""])[0].strip():
            try:
                source_date = date.fromisoformat(text)
            except ValueError:
                problems["source_date"] = "date"
        if source_name and len(source_name) > 500:
            problems["source_name"] = "long"
        try:
            config = from_form(form)
        except FormError as exc:
            raise FormError(problems | exc.problems) from None
        if problems:
            raise FormError(problems)
        try:
            async with self._sessions.begin() as session:
                template, university = await self._unchanged(session, template_id, state)
                known = TemplateConfig.model_validate(template.config)
                if to_form(known) == to_form(config):
                    config = known  # Only its order differs, so no new version is needed.
                data = TemplateInput(
                    university=university,
                    faculty=template.faculty,
                    lang=template.lang,
                    source_name=source_name,
                    source_date=source_date,
                    config=config,
                )
                saved = await TemplateService(TemplateRepository(session)).save(data)
                if saved.id != template_id or state != state_of(saved):
                    write_audit(session, actor, "template.saved", "template", saved.id)
                return saved.id
        except IntegrityError:
            raise Refused("stale") from None

    async def approve(self, template_id: int, state: str, actor: str) -> None:
        """Exactly the version that was shown becomes the one that students are checked against."""
        async with self._sessions.begin() as session:
            template, university = await self._unchanged(session, template_id, state)
            if university is None:
                raise Refused("common_template")
            if template.status != TemplateStatus.DRAFT:
                raise Refused("not_draft")
            if not template.source_name or template.source_date is None:
                raise Refused("no_source")
            await TemplateService(TemplateRepository(session)).approve(template_id)
            write_audit(session, actor, "template.approved", "template", template_id)

    @staticmethod
    async def _unchanged(
        session, template_id: int, state: str
    ) -> tuple[Template, UniversityInput | None]:
        panel, repository = PanelRepository(session), TemplateRepository(session)
        template = await panel.locked_template(template_id)
        if template is None:
            raise Refused("gone")
        latest = await repository.latest(template.university_id, template.faculty, template.lang)
        if latest.id != template_id or state_of(template) != state:
            raise Refused("stale")
        if template.university_id is None:
            return template, None
        known = await repository.university(template.university_id)
        return template, UniversityInput(name=known.name, region=known.region, type=known.type)


def _university_problems(name: str, region: str, type_: str) -> dict[str, str]:
    problems = {}
    if not 3 <= len(" ".join(name.split())) <= 300:
        problems["name"] = "name"
    if len(region) > 100:
        problems["region"] = "long"
    if type_ not in set(UniversityType):
        problems["type"] = "choice"
    return problems


def _source_changes(old: Template, new: Template) -> list[Change]:
    changes = []
    for name in ("source_name", "source_date"):
        before, after = getattr(old, name), getattr(new, name)
        if before != after:
            texts = [[str(value)] if value else [] for value in (before, after)]
            changes.append(Change(name, *texts))
    return changes
