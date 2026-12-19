"""The panel of the administrator at /admin. Who builds the application sets app.state.panel."""

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.admin import auth, orders, reports, requests, templates, works
from app.api.admin.web import FOLDER, NotSignedIn, SecurityHeaders, show_refusal, to_login
from app.services.refused import Refused

ROUTERS = [module.router for module in (auth, templates, requests, orders, works, reports)]


def install(app: FastAPI) -> None:
    for router in ROUTERS:
        app.include_router(router, prefix="/admin")
    app.mount("/admin/static", StaticFiles(directory=FOLDER / "static"))
    app.add_exception_handler(NotSignedIn, to_login)
    app.add_exception_handler(Refused, show_refusal)
    app.add_middleware(SecurityHeaders)
