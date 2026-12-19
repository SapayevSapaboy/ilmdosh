"""What every page of the panel needs: the session, protection of forms, templates, answers."""

from collections.abc import Awaitable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlencode, urlsplit

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from starlette.datastructures import FormData, MutableHeaders

from app.api.admin import labels
from app.i18n import label
from app.services.access import AccessService
from app.services.admin.accounts import Account, AccountService
from app.services.admin.overview import Overview
from app.services.admin.requests import RequestPanel
from app.services.admin.templates import TemplatePanel
from app.services.checks import CheckService
from app.services.fixes import FixService
from app.services.health import HealthService
from app.services.limits import TASHKENT
from app.services.payments import PaymentService
from app.services.refused import Refused
from app.services.trials import TrialService

FOLDER = Path(__file__).resolve().parent
COOKIE = "ilmdosh_panel"
MAX_FILE_BYTES = 20 * 1024 * 1024
# The other fields of the form are small.
MAX_BODY_BYTES = MAX_FILE_BYTES + 1024 * 1024
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
}


@dataclass(frozen=True)
class Panel:
    accounts: AccountService
    templates: TemplatePanel
    trials: TrialService
    requests: RequestPanel
    overview: Overview
    access: AccessService
    checks: CheckService
    fixes: FixService
    payments: PaymentService
    # Payments are tests, and the page with money says so.
    payment_test_mode: bool = True
    health: HealthService | None = None


class SecurityHeaders:
    def __init__(self, app) -> None:
        self._app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/admin"):
            await self._app(scope, receive, send)
            return

        async def guarded(message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(HEADERS)
                static = scope["path"].startswith("/admin/static/")
                headers["Cache-Control"] = "no-cache" if static else "no-store"
            await send(message)

        await self._app(scope, receive, guarded)


class NotSignedIn(Exception):
    pass


async def to_login(request: Request, _: NotSignedIn) -> Response:
    if request.headers.get("HX-Request"):
        return Response(status_code=401, headers={"HX-Redirect": "/admin/login"})
    return RedirectResponse("/admin/login", 303)


async def show_refusal(request: Request, exc: Refused) -> Response:
    return render(request, "refused.html", 409, code=exc.code)


def get_panel(request: Request) -> Panel:
    return request.app.state.panel


PanelDep = Annotated[Panel, Depends(get_panel)]


async def signed_in(request: Request, panel: PanelDep) -> Account:
    account = await panel.accounts.current(request.cookies.get(COOKIE))
    if account is None:
        raise NotSignedIn
    request.state.account = account
    return account


User = Annotated[Account, Depends(signed_in)]


async def administrator(user: User) -> Account:
    if not user.is_admin:
        raise Refused("role")
    return user


Administrator = Annotated[Account, Depends(administrator)]


def ensure_same_site(request: Request, max_bytes: int) -> None:
    """Forms of other sites are refused before their body is read."""
    site, origin = request.headers.get("Sec-Fetch-Site"), request.headers.get("Origin")
    foreign = site is not None and site != "same-origin"
    if origin is not None and urlsplit(origin).netloc != request.headers.get("Host"):
        foreign = True
    if foreign:
        raise HTTPException(403)
    length = request.headers.get("Content-Length", "")
    if not length.isdigit():
        raise HTTPException(411)
    if int(length) > max_bytes:
        raise HTTPException(413)


async def signed_form(request: Request, user: User) -> FormData:
    """The body is read only for a person who has entered."""
    ensure_same_site(request, MAX_BODY_BYTES)
    form = await request.form(max_files=1)
    if not labels.same(str(form.get("csrf", "")), user.csrf):
        raise HTTPException(403)
    return form


Form = Annotated[FormData, Depends(signed_form)]


def text(form: FormData, name: str) -> str:
    value = form.get(name)
    return value.strip() if isinstance(value, str) else ""


def number(form: FormData, name: str) -> int | None:
    value = text(form, name)
    return int(value) if value.isascii() and value.isdigit() and len(value) < 10 else None


def lists(form: FormData) -> dict[str, list[str]]:
    return {
        name: [value for value in form.getlist(name) if isinstance(value, str)] for name in form
    }


def ensure_sure(form: FormData) -> None:
    """Dangerous actions have a box to tick."""
    if text(form, "sure") != "yes":
        raise Refused("not_sure")


def day_of(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def go(url: str, **params: str) -> Response:
    return RedirectResponse(f"{url}?{urlencode(params)}" if params else url, 303)


async def act(action: Awaitable[Any], url: str, done: str) -> Response:
    """Do it and show the page again with the result."""
    try:
        await action
    except Refused as exc:
        return go(url, refused=exc.code)
    return go(url, message=done)


def download(name: str, data: bytes) -> Response:
    """Names are made by the program, so they are plain ASCII."""
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    return Response(data, media_type="application/octet-stream", headers=headers)


def _time(moment: datetime | None) -> str:
    return moment.astimezone(TASHKENT).strftime("%d.%m.%Y %H:%M") if moment else "—"


def _day(day: date | None) -> str:
    return day.strftime("%d.%m.%Y") if day else "—"


def _money(amount: int) -> str:
    return f"{amount:,}".replace(",", " ")


def _environment() -> Environment:
    environment = Environment(
        loader=FileSystemLoader(FOLDER / "templates"),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    environment.filters |= {"time": _time, "day": _day, "money": _money}
    environment.globals |= {
        "t": label,
        "path_label": labels.path_label,
        "field_label": labels.field_label,
        "hint": labels.hint,
        "option": labels.option,
        "error_text": labels.error_text,
        "action_text": labels.action_text,
        "change_text": labels.change_text,
    }
    return environment


_templates = _environment()


def _known(prefix: str, code: str | None) -> str | None:
    """Only texts of the panel can be shown, whatever the address holds."""
    return labels.find(f"{prefix}.{code}") if code else None


def render(
    request: Request, name: str, status: int = 200, **context: Mapping[str, Any] | Any
) -> HTMLResponse:
    query = request.query_params
    page = _templates.get_template(name).render(
        user=getattr(request.state, "account", None),
        path=request.url.path,
        message=_known("message", query.get("message")),
        refusal=_known("refused", query.get("refused")),
        **context,
    )
    return HTMLResponse(page, status)
