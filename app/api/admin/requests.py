from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.api.admin.web import Form, PanelDep, User, act, download, ensure_sure, number, render
from app.models.enums import RequestStatus

router = APIRouter(prefix="/requests")

FILTERS = ("open", *(status.value for status in RequestStatus), "all")
PageNumber = Annotated[int, Query(ge=1, le=100_000)]


@router.get("")
async def requests(
    request: Request, _: User, panel: PanelDep, status: str = "open", page: PageNumber = 1
) -> Response:
    status = status if status in FILTERS else "open"
    rows, more = await panel.requests.list(status, page)
    return render(
        request,
        "requests.html",
        rows=rows,
        more=more,
        page=page,
        chosen=status,
        filters=FILTERS,
    )


@router.get("/{request_id}")
async def one(request: Request, request_id: int, _: User, panel: PanelDep) -> Response:
    found = await panel.requests.get(request_id)
    if found is None:
        raise HTTPException(404)
    item, university = found
    usable = await panel.templates.usable() if item.closed_at is None else []
    return render(request, "request.html", item=item, university=university, usable=usable)


@router.post("/{request_id}/start")
async def start(request_id: int, user: User, _: Form, panel: PanelDep) -> Response:
    action = panel.requests.start(request_id, user.actor)
    return await act(action, f"/admin/requests/{request_id}", "saved")


@router.post("/{request_id}/finish")
async def finish(request_id: int, user: User, form: Form, panel: PanelDep) -> Response:
    ensure_sure(form)  # The student is told at once.
    action = panel.requests.finish(request_id, number(form, "university_id") or 0, user.actor)
    return await act(action, f"/admin/requests/{request_id}", "request_closed")


@router.post("/{request_id}/reject")
async def reject(request_id: int, user: User, form: Form, panel: PanelDep) -> Response:
    ensure_sure(form)
    action = panel.requests.reject(request_id, user.actor)
    return await act(action, f"/admin/requests/{request_id}", "request_closed")


@router.post("/{request_id}/document")
async def document(request_id: int, user: User, _: Form, panel: PanelDep) -> Response:
    return download(*await panel.requests.document(request_id, user.actor))
