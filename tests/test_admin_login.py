"""Who enters the panel, and what is refused before anything is done."""

import logging
import re
import time
from types import SimpleNamespace

import httpx
import pytest

from app import create_admin
from app.api.admin import ROUTERS
from app.api.main import WithoutQuery, create_app
from app.config import load_settings
from app.crypto import panel_cipher
from app.models.enums import AdminRole
from app.services.admin.accounts import (
    IDLE_SECONDS,
    PER_LOGIN_AND_ADDRESS,
    SESSION_SECONDS,
    AccountEditor,
)
from app.services.admin.security import (
    STEP_SECONDS,
    check_password,
    code_at,
    hash_password,
    matching_step,
)
from tests.panel import PASSWORD, SAME_SITE, panel, plain

# RFC 6238, appendix B, the last six digits.
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"


@pytest.mark.parametrize(
    ("moment", "code"),
    [(59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (20000000000, "353130")],
)
def test_codes_follow_the_standard(moment, code):
    assert code_at(RFC_SECRET, moment // STEP_SECONDS) == code
    assert matching_step(RFC_SECRET, f"{code[:3]} {code[3:]}", moment) == moment // STEP_SECONDS
    assert matching_step(RFC_SECRET, code, moment + STEP_SECONDS) is not None
    assert matching_step(RFC_SECRET, code, moment + 3 * STEP_SECONDS) is None
    assert matching_step(RFC_SECRET, "", moment) is None


def test_password_is_not_stored():
    stored = hash_password(PASSWORD)
    assert PASSWORD not in stored and stored != hash_password(PASSWORD)
    assert check_password(PASSWORD, stored) and not check_password(PASSWORD + "x", stored)


async def test_entering_and_leaving(database):
    async with panel(database) as p:
        boss = await p.person()
        assert (await boss.get("")).headers["location"] == "/admin/login"
        answer = await boss.enter()
        assert answer.headers["location"] == "/admin"
        cookie = answer.headers["set-cookie"].lower()
        for part in ("httponly", "secure", "samesite=strict", "path=/admin"):
            assert part in cookie
        assert "Kutayotgan ishlar" in plain(await boss.get(""))
        await boss.post("/logout")
        assert (await boss.get("")).status_code == 303
        assert await p.actions() == ["admin.created", "admin.login"]


async def test_wrong_password_code_and_login_look_the_same(database):
    async with panel(database) as p:
        boss = await p.person()
        right = boss.login
        answers = [await boss.enter(password="boshqa"), await boss.enter(code="000000")]
        boss.login = "hech-kim"
        answers.append(await boss.enter())
        assert [a.status_code for a in answers] == [401] * 3
        texts = {re.sub(r'value="[^"]*"', "", a.text) for a in answers}
        assert len(texts) == 1
        boss.login = right
        await AccountEditor(p.w.sessions, p.w.cipher).disable("boss")
        assert (await boss.enter()).status_code == 401


async def test_a_code_works_once(database):
    async with panel(database) as p:
        boss = await p.entered()
        assert (await boss.enter()).status_code == 401
        p.now += STEP_SECONDS
        assert (await boss.enter()).status_code == 303


async def test_attempts_are_limited(database):
    async with panel(database) as p:
        boss = await p.person()
        for _ in range(PER_LOGIN_AND_ADDRESS):
            assert (await boss.enter(password="xato")).status_code == 401
        answer = await boss.enter()  # Even the right password has to wait.
        assert answer.status_code == 429 and "15 daqiqadan" in plain(answer)
        ttl = [await p.w.redis.ttl(k) async for k in p.w.redis.scan_iter("admin:attempts:*")]
        assert len(ttl) == 3 and all(0 < seconds <= 900 for seconds in ttl)


async def test_session_ends(database):
    async with panel(database) as p:
        boss = await p.entered()
        (key,) = [k async for k in p.w.redis.scan_iter("admin:session:*")]
        # The token itself is not in Redis.
        assert boss.http.cookies["ilmdosh_panel"] not in key.decode()
        assert 0 < await p.w.redis.ttl(key) <= IDLE_SECONDS
        p.now += SESSION_SECONDS + 1
        assert (await boss.get("")).status_code == 303

        boss = await p.entered("second")
        await AccountEditor(p.w.sessions, p.w.cipher).save(
            "second", "yangi-uzun-parol", boss.secret, None
        )
        assert (await boss.get("")).status_code == 303  # A new password ends old sessions.

        boss = await p.entered("third")
        await AccountEditor(p.w.sessions, p.w.cipher).disable("third")
        assert (await boss.get("")).status_code == 303


async def test_forms_of_other_sites_are_refused(database):
    async with panel(database) as p:
        boss = await p.entered()
        await boss.get("")
        data = {"csrf": boss._csrf}
        post = boss.http.post
        for headers in ({"Origin": "https://evil.test"}, {"Sec-Fetch-Site": "cross-site"}):
            assert (await post("/admin/logout", data=data, headers=headers)).status_code == 403
            assert (await post("/admin/login", data={}, headers=headers)).status_code == 403
        for wrong in ({}, {"csrf": "x"}, {"csrf": "ў"}):
            answer = await post("/admin/logout", data=wrong, headers=SAME_SITE)
            assert answer.status_code == 403
        assert (await boss.get("")).status_code == 200


async def test_every_address_needs_a_session(database):
    """A new page without a check of the session would fail here."""
    async with panel(database) as p:
        stranger = await p.person()
        routes = [r for router in ROUTERS for r in router.routes]
        assert len(routes) > 30
        for route in routes:
            if route.path == "/login":
                continue
            path = "/admin" + re.sub(r"\{\w+\}", "1", route.path)
            for method in route.methods:
                answer = await stranger.http.request(method, path, headers=SAME_SITE)
                assert answer.status_code == 303, route.path
                assert answer.headers["location"] == "/admin/login"
        answer = await stranger.http.get("/admin/trials/1", headers={"HX-Request": "true"})
        assert answer.headers["HX-Redirect"] == "/admin/login"


async def test_operator_cannot_do_the_work_of_an_administrator(database):
    async with panel(database) as p:
        operator = await p.entered("op", AdminRole.OPERATOR)
        page = plain(await operator.get(""))
        assert "Statistika" not in page and "Shablonlar" in page
        assert "Foydalanuvchilar" not in page
        for path in ("/statistics", "/audit", "/users"):
            assert (await operator.get(path)).status_code == 409
        for path in (
            "/templates/1/approve",
            "/universities/1",
            "/payments/1/refunded",
            "/payments/1/undo",
            "/fixes/1/decide",
        ):
            answer = await operator.post(path, sure="yes", decision="allow")
            assert answer.status_code == 409 and "faqat admin" in plain(answer)


async def test_headers_protect_the_pages(database):
    async with panel(database) as p:
        boss = await p.person()
        page = await boss.get("/login")
        policy = page.headers["content-security-policy"]
        assert "default-src 'none'" in policy and "unsafe" not in policy
        assert "frame-ancestors 'none'" in policy
        assert page.headers["cache-control"] == "no-store"
        assert page.headers["x-content-type-options"] == "nosniff"
        # The policy forbids scripts and styles inside a page.
        assert "<style" not in page.text and " style=" not in page.text
        script = re.search(r'src="(/admin/static/htmx[^"]+)"', page.text)[1]
        assert (await boss.http.get(script)).status_code == 200


async def test_addresses_show_only_known_messages(database):
    async with panel(database) as p:
        boss = await p.entered()
        page = await boss.get("", message="<b>salom</b>", refused="stale")
        assert "salom" not in page.text and "shablon o'zgargan" in plain(page)


async def test_application_hides_its_description():
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as http:
        assert (await http.get("/admin/login")).status_code == 200
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert (await http.get(path)).status_code == 404


def test_searched_numbers_are_not_logged():
    args = ("10.0.0.1:1", "GET", "/admin/orders?q=998901234567", "1.1", 200)
    record = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d', args, None)
    assert WithoutQuery().filter(record)
    assert "/admin/orders HTTP" in record.getMessage() and "998" not in record.getMessage()


async def test_account_is_made_on_the_command_line(database, monkeypatch, capsys):
    cipher = panel_cipher(load_settings())
    settings = load_settings().model_copy(update={"postgres_db": database[0].database})
    monkeypatch.setattr(create_admin, "get_settings", lambda: settings)
    monkeypatch.setattr(create_admin, "getpass", lambda _: PASSWORD)
    secrets = []

    def phone(_):
        shown = capsys.readouterr().out
        secrets.append(re.search(r"[A-Z2-7]{32}", shown)[0])
        return code_at(secrets[-1], int(time.time() // STEP_SECONDS))

    monkeypatch.setattr("builtins.input", phone)

    async def run(login="Ali", role=None, reset=False, disable=False) -> int:
        options = SimpleNamespace(login=login, role=role, reset=reset, disable=disable)
        return await create_admin.run(options)

    assert await run() == 1  # A role is needed.
    assert await run(reset=True) == 1  # There is nobody yet.
    assert await run(role="operator") == 0
    assert await run(role="admin") == 1  # Not changed by accident.
    async with panel(database) as p:
        [(login, role, stored)] = await p.rows("SELECT login, role, totp_secret FROM admins")
        assert (login, role) == ("ali", "operator") and secrets[0] not in stored
        assert cipher.decrypt_text(stored, "ali") == secrets[0]
        assert await run(reset=True) == 0 and await run(disable=True) == 0
        [(role, active, stored)] = await p.rows("SELECT role, is_active, totp_secret FROM admins")
        assert (role, active, cipher.decrypt_text(stored, "ali")) == ("operator", False, secrets[1])
        assert secrets[0] != secrets[1]
        monkeypatch.setattr("builtins.input", lambda _: "000000")
        assert await run(login="vali", role="admin") == 1
        assert await p.rows("SELECT count(*) FROM admins") == [(1,)]
