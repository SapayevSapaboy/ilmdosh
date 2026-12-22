"""Errors, works of students and the permission to open them."""

from fastapi import APIRouter, HTTPException, Request, Response

from app.api.admin.requests import PageNumber
from app.api.admin.web import (
    Form,
    PanelDep,
    User,
    act,
    day_of,
    download,
    ensure_sure,
    number,
    render,
    text,
)
from app.models.enums import CheckStatus
from app.services.access import KINDS, REASONS, blocks_asking, is_open
from app.services.admin.overview import ERROR_FILTERS, WorkFilter

router = APIRouter()


@router.get("/errors")
async def errors(request: Request, _: User, panel: PanelDep, kind: str = "ours") -> Response:
    kind = kind if kind in ERROR_FILTERS else "ours"
    rows = await panel.overview.failures(kind)
    return render(request, "errors.html", rows=rows, kind=kind, filters=ERROR_FILTERS)


@router.get("/complaints")
async def complaints(request: Request, _: User, panel: PanelDep) -> Response:
    return render(request, "complaints.html", rows=await panel.overview.complaints())


@router.get("/documents")
async def documents(
    request: Request,
    _: User,
    panel: PanelDep,
    q: str = "",
    status: str = "",
    start: str = "",
    end: str = "",
    page: PageNumber = 1,
) -> Response:
    query = WorkFilter(
        text=q[:128],
        status=status if status in set(CheckStatus) else "",
        start=day_of(start),
        end=day_of(end),
        page=page,
    )
    rows, more = await panel.overview.works(query)
    return render(
        request,
        "documents.html",
        rows=rows,
        more=more,
        page=page,
        query=query,
        statuses=CheckStatus,
    )


@router.get("/documents/{document_id}")
async def document(request: Request, document_id: int, _: User, panel: PanelDep) -> Response:
    page = await panel.overview.document(document_id)
    if page is None:
        raise HTTPException(404)
    return render(
        request,
        "document.html",
        page=page,
        allowed=any(map(is_open, page.access)),
        can_ask=not any(map(blocks_asking, page.access)),
        reasons=REASONS,
    )


@router.post("/documents/{document_id}/ask")
async def ask(document_id: int, user: User, form: Form, panel: PanelDep) -> Response:
    action = panel.access.ask(document_id, text(form, "reason"), user.actor)
    return await act(action, f"/admin/documents/{document_id}", "access_asked")


@router.post("/documents/{document_id}/open")
async def open_file(document_id: int, user: User, form: Form, panel: PanelDep) -> Response:
    kind = text(form, "kind")
    if kind not in KINDS:
        raise HTTPException(422)
    file = await panel.access.open(document_id, kind, number(form, "item"), user.actor)
    return download(*file)


@router.post("/checks/{check_id}/restart")
async def restart_check(check_id: int, user: User, form: Form, panel: PanelDep) -> Response:
    action = panel.checks.restart(check_id, user.actor)
    return await act(action, f"/admin/documents/{number(form, 'document_id') or 0}", "restarted")


@router.post("/fixes/{fix_id}/restart")
async def restart_fix(fix_id: int, user: User, form: Form, panel: PanelDep) -> Response:
    if text(form, "first"):
        ensure_sure(form)
    action = panel.fixes.restart(fix_id, user.actor, may_reopen=user.is_admin)
    return await act(action, f"/admin/documents/{number(form, 'document_id') or 0}", "restarted")
