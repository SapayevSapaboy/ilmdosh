from fastapi import APIRouter, HTTPException, Request, Response

from app.api.admin.requests import PageNumber
from app.api.admin.web import (
    Administrator,
    Form,
    PanelDep,
    User,
    act,
    day_of,
    ensure_sure,
    number,
    render,
    text,
)
from app.models.enums import OrderStatus
from app.services.admin.overview import OrderFilter
from app.services.payments.core import UNDO_TIME
from app.services.refused import Refused

router = APIRouter()

PROVIDERS = ("click", "payme")
FILTERS = ("refunds", "reviews", *(status.value for status in OrderStatus))


@router.get("/orders")
async def orders(
    request: Request,
    _: User,
    panel: PanelDep,
    q: str = "",
    status: str = "",
    provider: str = "",
    start: str = "",
    end: str = "",
    page: PageNumber = 1,
) -> Response:
    query = OrderFilter(
        text=q[:128],
        status=status if status in FILTERS else "",
        provider=provider if provider in PROVIDERS else "",
        start=day_of(start),
        end=day_of(end),
        page=page,
    )
    rows, more = await panel.overview.orders(query)
    return render(
        request,
        "orders.html",
        rows=rows,
        more=more,
        page=page,
        query=query,
        filters=FILTERS,
        providers=PROVIDERS,
        test_mode=panel.payment_test_mode,
    )


@router.get("/orders/{order_id}")
async def order(request: Request, order_id: int, _: User, panel: PanelDep) -> Response:
    page = await panel.overview.order(order_id)
    if page is None:
        raise HTTPException(404)
    minutes = int(UNDO_TIME.total_seconds() // 60)
    return render(request, "order.html", page=page, undo_minutes=minutes)


async def _must(action, code: str) -> None:
    """These operations answer False when somebody has been faster."""
    if not await action:
        raise Refused(code)


@router.post("/payments/{payment_id}/refunded")
async def refunded(payment_id: int, user: Administrator, form: Form, panel: PanelDep) -> Response:
    ensure_sure(form)
    action = _must(panel.payments.mark_refunded(payment_id, user.actor), "already")
    return await act(action, f"/admin/orders/{number(form, 'order_id') or 0}", "refunded")


@router.post("/payments/{payment_id}/undo")
async def undo_refund(
    payment_id: int, user: Administrator, form: Form, panel: PanelDep
) -> Response:
    action = _must(panel.payments.undo_refund(payment_id, user.actor), "too_late")
    return await act(action, f"/admin/orders/{number(form, 'order_id') or 0}", "refund_undone")


@router.post("/fixes/{fix_id}/decide")
async def decide(fix_id: int, user: Administrator, form: Form, panel: PanelDep) -> Response:
    decision = text(form, "decision")
    if decision not in ("allow", "reject"):
        raise HTTPException(422)
    ensure_sure(form)
    action = _must(panel.fixes.decide(fix_id, decision == "allow", user.actor), "already")
    return await act(action, f"/admin/orders/{number(form, 'order_id') or 0}", "decided")
