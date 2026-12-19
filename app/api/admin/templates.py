"""Universities, their requirements and trials of them."""

from fastapi import APIRouter, HTTPException, Request, Response
from starlette.datastructures import UploadFile

from app.api.admin.web import (
    MAX_FILE_BYTES,
    Administrator,
    Form,
    Panel,
    PanelDep,
    User,
    act,
    download,
    ensure_sure,
    go,
    lists,
    number,
    render,
    text,
)
from app.models.enums import UniversityType
from app.services.admin.template_form import GROUPS, SECTION_FIELDS, FormError
from app.services.admin.templates import NewTemplate, TemplatePage
from app.services.refused import Refused
from docengine.template import UNTITLED_SECTIONS, Lang, SectionKey

router = APIRouter()


@router.get("/templates")
async def universities(request: Request, _: User, panel: PanelDep, q: str = "") -> Response:
    rows = await panel.templates.universities(q[:300])
    return render(request, "universities.html", rows=rows, q=q)


async def _new_page(
    request: Request, panel: Panel, data: NewTemplate, problems: dict, refusal: str | None = None
) -> Response:
    rows = await panel.templates.universities()
    known = next((r for r in rows if r.id == data.university_id), None)
    if data.university_id is not None and known is None:
        raise HTTPException(404)
    return render(
        request,
        "template_new.html",
        422 if problems or refusal else 200,
        data=data,
        known=known,
        rows=rows,
        problems=problems,
        problem=refusal,
        types=list(UniversityType),
        langs=list(Lang),
    )


@router.get("/templates/new")
async def new_template(
    request: Request, _: User, panel: PanelDep, name: str = "", university: int | None = None
) -> Response:
    data = NewTemplate(lang=Lang.UZ_LATN, name=name[:300], university_id=university)
    return await _new_page(request, panel, data, {})


@router.post("/templates/new")
async def create_template(request: Request, user: User, form: Form, panel: PanelDep) -> Response:
    names = ("lang", "faculty", "name", "region", "type")
    data = NewTemplate(
        **{name: text(form, name) for name in names},
        university_id=number(form, "university_id"),
        copy_from=number(form, "copy_from"),
    )
    try:
        template_id = await panel.templates.create(data, user.actor)
    except FormError as exc:
        return await _new_page(request, panel, data, exc.problems)
    except Refused as exc:
        return await _new_page(request, panel, data, {}, exc.code)
    return go(f"/admin/templates/{template_id}/edit", message="template_created")


@router.get("/universities/{university_id}")
async def university(request: Request, university_id: int, _: User, panel: PanelDep) -> Response:
    row = await panel.templates.university(university_id)
    if row is None:
        raise HTTPException(404)
    return render(request, "university.html", row=row, types=list(UniversityType))


@router.post("/universities/{university_id}")
async def change_university(
    university_id: int, user: Administrator, form: Form, panel: PanelDep
) -> Response:
    url = f"/admin/universities/{university_id}"
    try:
        action = panel.templates.update_university(
            university_id,
            text(form, "name"),
            text(form, "region"),
            text(form, "type"),
            text(form, "active") == "yes",
            user.actor,
        )
        return await act(action, url, "saved")
    except FormError:
        return go(url, refused="university_fields")


async def _page(panel: Panel, template_id: int, compare_with: int | None = None) -> TemplatePage:
    page = await panel.templates.page(template_id, compare_with)
    if page is None:
        raise HTTPException(404)
    return page


@router.get("/templates/{template_id}")
async def template(
    request: Request, template_id: int, _: User, panel: PanelDep, compare: int | None = None
) -> Response:
    page = await _page(panel, template_id, compare)
    return render(request, "template.html", page=page)


def _edit_page(
    request: Request, page: TemplatePage, values: dict, state: str, problems: dict
) -> Response:
    return render(
        request,
        "template_edit.html",
        422 if problems else 200,
        page=page,
        values=values,
        state=state,
        problems=problems,
        groups=GROUPS,
        section_fields=SECTION_FIELDS,
        sections=_ordered(values),
        untitled=UNTITLED_SECTIONS,
        langs=sorted(Lang, key=lambda lang: lang != page.template.lang),
    )


def _ordered(values: dict[str, list[str]]) -> list[SectionKey]:
    """Sections of the work first, in their order."""

    def place(key: SectionKey) -> float:
        order = (values.get(f"sections.{key}.order") or [""])[0]
        chosen = bool(values.get(f"sections.{key}.on"))
        return int(order) if chosen and order.isascii() and order.isdigit() else float("inf")

    return sorted(SectionKey, key=place)


@router.get("/templates/{template_id}/edit")
async def edit_template(request: Request, template_id: int, _: User, panel: PanelDep) -> Response:
    page = await _page(panel, template_id)
    if not page.is_latest:
        return go(f"/admin/templates/{page.versions[0].id}/edit")
    return _edit_page(request, page, page.form, page.state, {})


@router.post("/templates/{template_id}/edit")
async def save_template(
    request: Request, template_id: int, user: User, form: Form, panel: PanelDep
) -> Response:
    values, state = lists(form), text(form, "state")
    try:
        saved = await panel.templates.save(template_id, state, values, user.actor)
    except FormError as exc:
        page = await _page(panel, template_id)
        return _edit_page(request, page, values, state, exc.problems)
    return go(f"/admin/templates/{saved}", message="saved")


@router.post("/templates/{template_id}/approve")
async def approve(template_id: int, user: Administrator, form: Form, panel: PanelDep) -> Response:
    ensure_sure(form)
    action = panel.templates.approve(template_id, text(form, "state"), user.actor)
    return await act(action, f"/admin/templates/{template_id}", "approved")


@router.post("/templates/{template_id}/trials")
async def start_trial(template_id: int, user: User, form: Form, panel: PanelDep) -> Response:
    await _page(panel, template_id)
    url, file = f"/admin/templates/{template_id}", form.get("file")
    if not isinstance(file, UploadFile) or not (file.filename or "").lower().endswith(
        (".doc", ".docx")
    ):
        return go(url, refused="file_type")
    if (file.size or 0) > MAX_FILE_BYTES:
        return go(url, refused="file_size")
    action = panel.trials.start(template_id, await file.read(), user.actor)
    return await act(action, url, "trial_started")


@router.get("/trials/{trial_id}")
async def trial(request: Request, trial_id: int, _: User, panel: PanelDep) -> Response:
    """A part of the page of a template, which asks for it again until the trial ends."""
    view = await panel.trials.view(trial_id)
    if view is None:
        raise HTTPException(404)
    return render(request, "_trial.html", trial=view)


@router.get("/trials/{trial_id}/report")
async def trial_report(trial_id: int, _: User, panel: PanelDep) -> Response:
    data = await panel.trials.report(trial_id)
    if data is None:
        raise HTTPException(404)
    return download(f"sinov-{trial_id}.pdf", data)
