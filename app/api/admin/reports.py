from fastapi import APIRouter, Request, Response

from app.api.admin.requests import PageNumber
from app.api.admin.web import Administrator, PanelDep, render
from app.services.admin.overview import USER_STATES, UserFilter

router = APIRouter()

PERIODS = (7, 30, 90)


@router.get("/statistics")
async def statistics(
    request: Request, _: Administrator, panel: PanelDep, days: int = 30
) -> Response:
    days = days if days in PERIODS else 30
    data = await panel.overview.statistics(days)
    return render(
        request,
        "statistics.html",
        data=data,
        days=days,
        periods=PERIODS,
        test_mode=panel.payment_test_mode,
    )


@router.get("/users")
async def users(
    request: Request,
    _: Administrator,
    panel: PanelDep,
    q: str = "",
    state: str = "",
    page: PageNumber = 1,
) -> Response:
    """Nicknames are personal, so only the administrator sees them."""
    query = UserFilter(text=q[:64], state=state if state in USER_STATES else "", page=page)
    rows, more = await panel.overview.users(query)
    counts = await panel.overview.user_counts()
    return render(
        request,
        "users.html",
        rows=rows,
        more=more,
        page=page,
        query=query,
        counts=counts,
        states=USER_STATES,
    )


@router.get("/audit")
async def audit(
    request: Request, _: Administrator, panel: PanelDep, page: PageNumber = 1
) -> Response:
    rows, more = await panel.overview.audit(page)
    return render(request, "audit.html", rows=rows, more=more, page=page)
