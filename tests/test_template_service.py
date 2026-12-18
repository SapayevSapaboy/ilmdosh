import asyncio
from datetime import date

import pytest
from pydantic import ValidationError

from app.db import transaction
from app.load_template import load
from app.models import Template
from app.repositories.templates import TemplateRepository
from app.services.templates import TemplateError, TemplateInput, TemplateService
from docengine.template import Lang

UNIVERSITY = {"name": "Test University", "type": "state"}


def template_input(university=UNIVERSITY, faculty=None, source_date=date(2025, 1, 1), **body):
    return TemplateInput.model_validate(
        {
            "university": university,
            "faculty": faculty,
            "lang": "uz-latn",
            "source_name": "Rules",
            "source_date": source_date,
            "config": {"body": body},
        }
    )


def run(database, scenario):
    """Run scenario(service, session) in one committed transaction."""

    async def main():
        async with transaction(database[0]) as session:
            return await scenario(TemplateService(TemplateRepository(session)), session)

    return asyncio.run(main())


def test_draft_is_updated_but_approved_version_never_changes(database):
    async def scenario(service, session):
        first = await service.save(template_input(size_pt=12))
        same = await service.save(template_input(size_pt=13))
        assert (same.id, same.version) == (first.id, 1)
        await service.approve(first.id)

        assert (await service.save(template_input(size_pt=13))).id == first.id

        second = await service.save(template_input(size_pt=14))
        assert (second.version, second.status) == (2, "draft")
        await session.refresh(first)
        assert (first.status, first.config["body"]["size_pt"]) == ("approved", 13)

        await service.approve(second.id)
        await session.refresh(first)
        assert (first.status, second.status) == ("archived", "approved")
        with pytest.raises(TemplateError):
            await service.approve(first.id)

    run(database, scenario)


def test_approval_requires_source_date(database):
    async def scenario(service, session):
        template = await service.save(template_input(source_date=None, size_pt=14))
        with pytest.raises(TemplateError, match="source_date"):
            await service.approve(template.id)
        assert template.status == "draft"

    run(database, scenario)


def test_failed_approval_from_cli_saves_nothing(database):
    data = template_input(source_date=None, size_pt=14)
    with pytest.raises(TemplateError):
        asyncio.run(load(database[0], data, approve=True))

    async def scenario(service, session):
        assert await session.get(Template, 1) is None

    run(database, scenario)


def test_resolve_merges_by_priority_and_ignores_drafts(database):
    async def scenario(service, session):
        with pytest.raises(TemplateError):
            await service.resolve(None, None, Lang.UZ_LATN)

        common = await service.save(template_input(None, font="Arial", size_pt=12, line_spacing=1))
        university = await service.save(template_input(size_pt=14, line_spacing=1.5))
        faculty = await service.save(template_input(faculty="Law", line_spacing=2))
        await service.approve(common.id)
        await service.approve(university.id)
        university_id = university.university_id

        draft_ignored = await service.resolve(university_id, "Law", Lang.UZ_LATN)
        assert draft_ignored.config.body.line_spacing == 1.5
        assert draft_ignored.template.id == university.id

        await service.approve(faculty.id)
        resolved = await service.resolve(university_id, "Law", Lang.UZ_LATN)
        body = resolved.config.body
        assert (body.font, body.size_pt, body.line_spacing) == ("Arial", 14, 2)
        assert resolved.template.id == faculty.id

        other = await service.resolve(university_id, "Physics", Lang.UZ_LATN)
        assert other.template.id == university.id

    run(database, scenario)


def test_faculty_requires_university():
    with pytest.raises(ValidationError):
        template_input(None, faculty="Law")
