from fastapi import APIRouter, Request, Response

from app.api.admin.web import COOKIE, Form, PanelDep, User, ensure_same_site, go, render, text
from app.i18n import label
from app.services.admin.accounts import SESSION_SECONDS
from app.services.refused import Refused

router = APIRouter()

MAX_LOGIN_BYTES = 4096


@router.get("/login")
async def login_page(request: Request) -> Response:
    return render(request, "login.html", login="", problem=None)


@router.post("/login")
async def login(request: Request, panel: PanelDep) -> Response:
    ensure_same_site(request, MAX_LOGIN_BYTES)
    form = await request.form(max_files=0)
    name, password = text(form, "login"), form.get("password")
    password = password if isinstance(password, str) else ""
    address = request.client.host if request.client else ""
    try:
        token = await panel.accounts.login(name, password, text(form, "code"), address)
    except Refused as exc:
        status = 429 if exc.code == "attempts" else 401
        return render(request, "login.html", status, login=name, problem=exc.code)
    response = go("/admin")
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_SECONDS,
        path="/admin",
        secure=True,
        httponly=True,
        samesite="strict",
    )
    return response


@router.post("/logout")
async def logout(request: Request, _: Form, panel: PanelDep) -> Response:
    await panel.accounts.logout(request.cookies[COOKIE])
    response = go("/admin/login")
    response.delete_cookie(COOKIE, path="/admin", secure=True, httponly=True, samesite="strict")
    return response


@router.get("")
async def home(request: Request, _: User, panel: PanelDep) -> Response:
    state = await panel.health.check() if panel.health else {}
    down = [label(f"service.{name}") for name, works in state.items() if not works]
    return render(request, "home.html", todo=await panel.overview.todo(), down=down)
