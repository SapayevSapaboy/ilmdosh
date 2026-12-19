"""The panel over the test database, and a person who uses it like a browser."""

import html
import re
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from sqlalchemy import text

from app.api import admin
from app.api.admin.web import Panel
from app.models.enums import AdminRole
from app.repositories.admins import SessionRepository
from app.services.access import AccessService
from app.services.admin.accounts import AccountEditor, AccountService
from app.services.admin.overview import Overview
from app.services.admin.requests import RequestPanel
from app.services.admin.security import STEP_SECONDS, code_at, new_secret
from app.services.admin.templates import TemplatePanel
from app.services.trials import TrialProcessor, TrialService
from tests.fakes import World, world

PASSWORD = "uzun-sinov-paroli"
SAME_SITE = {"Origin": "https://test", "Sec-Fetch-Site": "same-origin"}


def plain(response: httpx.Response) -> str:
    """The words of a page in one line."""
    words = re.sub(r"<[^>]+>", " ", response.text)
    return " ".join(html.unescape(words).split())


class Person:
    def __init__(self, panel: "PanelWorld", login: str) -> None:
        self._panel, self.login, self.secret = panel, login, new_secret()
        transport = httpx.ASGITransport(app=panel.app, client=("10.0.0.1", 1))
        self.http = httpx.AsyncClient(transport=transport, base_url="https://test")
        self._csrf = ""

    async def enter(self, password: str = PASSWORD, code: str | None = None) -> httpx.Response:
        if code is None:
            code = code_at(self.secret, int(self._panel.now // STEP_SECONDS))
        data = {"login": self.login, "password": password, "code": code}
        return await self.http.post("/admin/login", data=data, headers=SAME_SITE)

    async def get(self, path: str, **params) -> httpx.Response:
        response = await self.http.get(f"/admin{path}", params=params or None)
        if found := re.search(r'name="csrf" value="([^"]+)"', response.text):
            self._csrf = found[1]
        return response

    async def post(self, path: str, files=None, **data) -> httpx.Response:
        """Follows to the next page, as a browser does."""
        if not self._csrf:
            await self.get("")
        response = await self.http.post(
            f"/admin{path}", data={"csrf": self._csrf} | data, files=files, headers=SAME_SITE
        )
        if response.status_code == 303:
            return await self.http.get(response.headers["location"])
        return response


class PanelWorld:
    def __init__(self, w: World, redis) -> None:
        self.w, self.now = w, time.time()
        templates = TemplatePanel(w.sessions, use_drafts=False)
        self.trials = TrialProcessor(w.sessions, w.storage, w.queue, w.engine, False)
        self.access = AccessService(w.sessions, w.storage)
        self.app = FastAPI()
        self.app.state.panel = Panel(
            accounts=AccountService(
                w.sessions, SessionRepository(redis), w.cipher, lambda: self.now
            ),
            templates=templates,
            trials=TrialService(w.sessions, w.storage, w.queue),
            requests=RequestPanel(w.sessions, w.storage, templates),
            overview=Overview(w.sessions),
            access=self.access,
            checks=w.checks,
            fixes=w.fixes,
            payments=w.payments,
        )
        admin.install(self.app)
        self.people: list[Person] = []

    async def person(self, login: str = "boss", role: AdminRole = AdminRole.ADMIN) -> Person:
        """Somebody with an account, who has not entered yet."""
        person = Person(self, login)
        self.people.append(person)
        await AccountEditor(self.w.sessions, self.w.cipher).save(
            login, PASSWORD, person.secret, role
        )
        return person

    async def entered(self, login: str = "boss", role: AdminRole = AdminRole.ADMIN) -> Person:
        person = await self.person(login, role)
        assert (await person.enter()).status_code == 303
        return person

    async def rows(self, query: str) -> list[tuple]:
        async with self.w.sessions() as session:
            return [tuple(row) for row in await session.execute(text(query))]

    async def change(self, query: str) -> None:
        async with self.w.sessions.begin() as session:
            await session.execute(text(query))

    async def actions(self) -> list[str]:
        return [row[0] for row in await self.rows("SELECT action FROM audit_log ORDER BY id")]


@asynccontextmanager
async def panel(database):
    async with world(database) as w:
        p = PanelWorld(w, w.redis)
        try:
            yield p
        finally:
            for person in p.people:
                await person.http.aclose()
