"""CLICK and Payme requests against the real database, through the real HTTP addresses.

The scenarios repeat those of the official test tools: the Postman set of CLICK and the
sandbox of Payme.
"""

import asyncio
import base64
import time
from contextlib import asynccontextmanager
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.api.payments import MAX_BODY_BYTES, router
from app.i18n import translate
from app.models import Order, Payment
from app.services.payments.click import ClickProvider
from app.services.payments.payme import PaymeProvider
from app.tariffs import Fiscal
from tests.fakes import world

PRICE = 49_000
TIYIN = PRICE * 100


class Client:
    def __init__(self, w, http) -> None:
        self.w, self._http = w, http
        self._trans_ids = iter(range(5001, 6000))

    # CLICK

    def click_data(self, order_id, **changes) -> dict[str, str]:
        data = {
            "click_trans_id": str(next(self._trans_ids)),
            "service_id": "11",
            "click_paydoc_id": "777",
            "merchant_trans_id": str(order_id),
            "amount": f"{PRICE}.0",
            "action": "0",
            "error": "0",
            "error_note": "Success",
            "sign_time": "2026-12-18 10:00:00",
        }
        return data | changes

    async def click(self, data: dict[str, str], sign: str | None = None) -> dict:
        path = "prepare" if data["action"] == "0" else "complete"
        body = data | {"sign_string": sign or self.w.click.sign(data)}
        response = await self._http.post(f"/payments/click/{path}", data=body)
        assert response.status_code == 200
        return response.json()

    async def prepared(self, order_id, **changes) -> dict[str, str]:
        """A prepared transaction, as the data of its Complete request."""
        data = self.click_data(order_id, **changes)
        answer = await self.click(data)
        assert answer["error"] == 0
        return data | {"action": "1", "merchant_prepare_id": str(answer["merchant_prepare_id"])}

    # Payme

    async def payme(self, method, login="Login:payme-test-key", **params) -> dict:
        headers = {"Authorization": "Basic " + base64.b64encode(login.encode()).decode()}
        body = {"id": 42, "method": method, "params": params}
        response = await self._http.post("/payments/payme", json=body, headers=headers)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/json")
        answer = response.json()
        assert answer["id"] == 42 or login != "Login:payme-test-key"
        return answer

    async def create(self, order_id, transaction_id="p1", amount=TIYIN, **changes) -> dict:
        values = {
            "id": transaction_id,
            "time": round(time.time() * 1000),
            "amount": amount,
            "account": {"order_id": str(order_id)},
        }
        return await self.payme("CreateTransaction", **values | changes)

    # Both

    async def raw(self, method, path, **options) -> httpx.Response:
        return await self._http.request(method, path, **options)

    async def rows(self, query: str) -> list:
        async with self.w.sessions() as session:
            return [tuple(row) for row in await session.execute(text(query))]

    async def age(self, hours: float) -> None:
        """Move payments into the past."""
        async with self.w.sessions.begin() as session:
            query = text("UPDATE payments SET created_at = created_at - CAST(:age AS interval)")
            await session.execute(query, {"age": timedelta(hours=hours)})


@asynccontextmanager
async def client(database):
    async with world(database) as w:
        app = FastAPI()
        app.include_router(router)
        app.state.payment_providers = {"click": w.click, "payme": w.payme}
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            yield Client(w, http)


def code(answer: dict) -> int | None:
    return answer.get("error", {}).get("code")


# CLICK


async def test_click_payment_opens_the_order_once(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        data = await c.prepared(order_id)
        # Prepare may be repeated.
        again = await c.click(data | {"action": "0"})
        assert str(again["merchant_prepare_id"]) == data["merchant_prepare_id"]

        answer = await c.click(data)
        assert answer == {
            "click_trans_id": int(data["click_trans_id"]),
            "merchant_trans_id": str(order_id),
            "merchant_confirm_id": int(data["merchant_prepare_id"]),
            "error": 0,
            "error_note": "Success",
        }
        for _ in range(2):
            assert (await c.click(data))["error"] == -4
        assert (await c.click(c.click_data(order_id)))["error"] == -4
        assert len(c.w.queue.fixes) == 1
        assert await c.rows("SELECT status, attempts_left FROM orders") == [("paid", 3)]
        assert await c.rows("SELECT status, reference FROM payments") == [("paid", "777")]


async def test_click_simultaneous_messages_open_the_order_once(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        data = await c.prepared(order_id)
        answers = await asyncio.gather(*(c.click(data) for _ in range(5)))
        assert sorted(answer["error"] for answer in answers) == [-4, -4, -4, -4, 0]
        assert len(c.w.queue.fixes) == 1
        assert await c.rows("SELECT count(*) FROM fixes") == [(1,)]


async def test_simultaneous_prepares_make_one_payment(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        data = c.click_data(order_id)
        answers = await asyncio.gather(*(c.click(data) for _ in range(5)))
        assert {answer["error"] for answer in answers} == {0}
        assert len({answer["merchant_prepare_id"] for answer in answers}) == 1
        assert await c.rows("SELECT count(*) FROM payments") == [(1,)]


async def test_click_refuses_wrong_requests(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        data = c.click_data(order_id)
        assert (await c.click(data, sign="0" * 32))["error"] == -1
        # A signature of other values.
        assert (await c.click(data | {"amount": "1.0"}, sign=c.w.click.sign(data)))["error"] == -1
        assert (await c.click(c.click_data(order_id, action="5")))["error"] == -3
        assert (await c.click(c.click_data(order_id, service_id="12")))["error"] == -8
        assert (await c.click(c.click_data(order_id, error="oops")))["error"] == -8
        for amount in ("1000.0", "49000.5", "4900000", "-49000", "nan", "", "1e99"):
            answer = await c.click(c.click_data(order_id, amount=amount))
            assert answer["error"] == -2, amount
        for wrong in ("999999", "0", "-1", "abc", "", "9" * 30):
            assert (await c.click(c.click_data(wrong)))["error"] == -5, wrong
        # Nothing is remembered and nothing is opened.
        assert await c.rows("SELECT count(*) FROM payments") == [(0,)]

        complete = await c.prepared(order_id)
        assert (await c.click(complete, sign="bad"))["error"] == -1
        assert (await c.click(complete | {"amount": "1000.0"}))["error"] == -2
        assert (await c.click(complete | {"merchant_prepare_id": "999"}))["error"] == -6
        assert (await c.click(complete | {"click_trans_id": "1"}))["error"] == -6
        assert await c.rows("SELECT status FROM orders") == [("created",)]
        assert c.w.queue.fixes == []


async def test_click_cancellation(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        data = await c.prepared(order_id)
        failed = data | {"error": "-5017"}
        for _ in range(2):
            assert (await c.click(failed))["error"] == -9
        # A cancelled transaction is never paid.
        assert (await c.click(data))["error"] == -9
        assert (await c.click(data | {"action": "0"}))["error"] == -9
        assert await c.rows("SELECT status FROM orders") == [("created",)]

        # The student pays with another transaction, then the money is returned.
        data = await c.prepared(order_id)
        assert (await c.click(data))["error"] == 0
        for _ in range(2):
            assert (await c.click(data | {"error": "-5017"}))["error"] == -9
        assert await c.rows("SELECT status FROM orders") == [("refunded",)]
        assert await c.w.click.refund_status(data["click_trans_id"]) == "refunded"
        assert (await c.rows("SELECT status, error FROM fixes")) == [("failed", "refunded")]
        kinds = await c.rows("SELECT kind FROM notices ORDER BY kind")
        assert kinds == [("admin_refunded",), ("student_refunded",)]


async def test_money_for_a_closed_order_waits_for_a_refund(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        data = await c.prepared(order_id)
        async with c.w.sessions() as session:
            order = await session.get(Order, order_id)
        await c.w.checks.delete(order.document_id)
        assert await c.rows("SELECT status FROM orders") == [("cancelled",)]
        assert (await c.click(c.click_data(order_id)))["error"] == -9
        # CLICK has taken the money already, so the answer is a success.
        assert (await c.click(data))["error"] == 0
        assert await c.rows("SELECT status FROM orders") == [("refund_pending",)]
        assert await c.rows("SELECT status FROM payments") == [("refund_pending",)]
        assert c.w.queue.fixes == []
        kinds = await c.rows("SELECT kind FROM notices ORDER BY kind")
        assert kinds == [("admin_refund",), ("student_refund",)]


async def test_second_payment_does_not_close_the_order(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        click = await c.prepared(order_id)
        assert "result" in await c.create(order_id)
        assert (await c.payme("PerformTransaction", id="p1"))["result"]["state"] == 2
        assert (await c.click(click))["error"] == 0
        query = "SELECT provider, status FROM payments ORDER BY provider"
        assert await c.rows(query) == [("click", "refund_pending"), ("payme", "paid")]
        assert len(c.w.queue.fixes) == 1
        [(payment_id,)] = await c.rows("SELECT id FROM payments WHERE provider = 'click'")
        assert await c.w.payments.mark_refunded(payment_id, "admin")
        assert await c.rows("SELECT status FROM orders") == [("paid",)]
        assert await c.rows("SELECT action FROM audit_log") == [("payment.refunded",)]


async def test_two_providers_at_once_open_the_order_once(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        click = await c.prepared(order_id)
        await c.create(order_id)
        await asyncio.gather(c.click(click), c.payme("PerformTransaction", id="p1"))
        assert len(c.w.queue.fixes) == 1
        assert await c.rows("SELECT count(*) FROM payments WHERE status = 'paid'") == [(1,)]


# Payme


async def test_payme_payment(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        account = {"order_id": str(order_id)}
        answer = await c.payme("CheckPerformTransaction", amount=TIYIN, account=account)
        assert answer["result"] == {"allow": True}

        now = round(time.time() * 1000)
        created = await c.create(order_id, time=now)
        assert created["result"]["state"] == 1
        assert await c.create(order_id, time=now) == created
        # Another transaction for an order that is being paid.
        other = await c.create(order_id, "p2")
        assert code(other) == -31008

        status = (await c.payme("CheckTransaction", id="p1"))["result"]
        assert status | {"create_time": 0} == {
            "create_time": 0,
            "perform_time": 0,
            "cancel_time": 0,
            "transaction": created["result"]["transaction"],
            "state": 1,
            "reason": None,
        }
        performed = await c.payme("PerformTransaction", id="p1")
        assert performed["result"]["state"] == 2 and performed["result"]["perform_time"] >= now
        assert await c.payme("PerformTransaction", id="p1") == performed
        assert len(c.w.queue.fixes) == 1
        assert await c.rows("SELECT status, amount FROM payments") == [("paid", PRICE)]

        paid = await c.payme("CheckPerformTransaction", amount=TIYIN, account=account)
        assert code(paid) == -31051 and paid["error"]["data"] == "order_id"

        statement = await c.payme("GetStatement", **{"from": now, "to": now})
        [row] = statement["result"]["transactions"]
        assert (row["id"], row["time"], row["amount"]) == ("p1", now, TIYIN)
        assert (row["account"], row["state"]) == (account, 2)
        empty = await c.payme("GetStatement", **{"from": 0, "to": now - 1})
        assert empty["result"] == {"transactions": []}


async def test_payme_refuses_wrong_requests(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        account = {"order_id": str(order_id)}
        for login in ("Login:wrong", "Paycom:payme-test-key", ""):
            for method in ("CheckPerformTransaction", "CreateTransaction", "GetStatement"):
                assert code(await c.payme(method, login=login)) == -32504
        assert code((await c.raw("POST", "/payments/payme")).json()) == -32504
        assert code((await c.raw("GET", "/payments/payme")).json()) == -32300

        async def check(amount, account=account):
            return await c.payme("CheckPerformTransaction", amount=amount, account=account)

        # The price in so'm instead of tiyin is a wrong amount too.
        for amount in (PRICE, 1, TIYIN + 1, 0):
            assert code(await check(amount)) == -31001, amount
            assert code(await c.create(order_id, amount=amount)) == -31001, amount
        for wrong in ("999999", "abc", "", "0", "9" * 30):
            answer = await check(TIYIN, {"order_id": wrong})
            assert code(answer) == -31050 and answer["error"]["data"] == "order_id"
            assert answer["error"]["message"]["uz"] == translate("payment.error_no_order")
        for bad in (str(TIYIN), 1.5, True, None, -1):
            assert code(await check(bad)) == -32600, bad
        assert code(await c.payme("CheckPerformTransaction", amount=TIYIN)) == -32600
        unknown = await c.payme("ChangePassword")
        assert code(unknown) == -32601 and unknown["error"]["data"] == "ChangePassword"
        for method in ("PerformTransaction", "CheckTransaction"):
            assert code(await c.payme(method, id="none")) == -31003
        assert code(await c.payme("CancelTransaction", id="none", reason=1)) == -31003
        assert await c.rows("SELECT count(*) FROM payments") == [(0,)]

        key = base64.b64encode(b"Login:payme-test-key").decode()
        headers = {"Authorization": f"Basic {key}"}
        for body, expected in ((b"{", -32700), (b"[]", -32600), (b'{"id": 1}', -32600)):
            response = await c.raw("POST", "/payments/payme", content=body, headers=headers)
            assert code(response.json()) == expected


async def test_payme_cancellation(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        await c.create(order_id)
        cancelled = await c.payme("CancelTransaction", id="p1", reason=3)
        assert cancelled["result"]["state"] == -1 and cancelled["result"]["cancel_time"]
        assert await c.payme("CancelTransaction", id="p1", reason=3) == cancelled
        assert code(await c.payme("PerformTransaction", id="p1")) == -31008
        status = (await c.payme("CheckTransaction", id="p1"))["result"]
        assert (status["state"], status["reason"]) == (-1, 3)
        assert await c.rows("SELECT status FROM orders") == [("created",)]

        await c.create(order_id, "p2")
        await c.payme("PerformTransaction", id="p2")
        returned = await c.payme("CancelTransaction", id="p2", reason=5)
        assert returned["result"]["state"] == -2
        assert await c.payme("CancelTransaction", id="p2", reason=5) == returned
        status = (await c.payme("CheckTransaction", id="p2"))["result"]
        assert (status["state"], status["reason"]) == (-2, 5) and status["perform_time"]
        assert await c.rows("SELECT status, fingerprint FROM orders") == [("refunded", None)]
        assert code(await c.create(order_id, "p3")) == -31051


async def test_payme_simultaneous_messages(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        created = await asyncio.gather(*(c.create(order_id, f"p{i}") for i in range(4)))
        assert sorted(str(code(answer)) for answer in created) == ["-31008"] * 3 + ["None"]
        [(winner,)] = await c.rows("SELECT transaction_id FROM payments")
        calls = [c.payme("PerformTransaction", id=winner) for _ in range(5)]
        answers = await asyncio.gather(*calls)
        assert all(answer == answers[0] for answer in answers)
        assert len(c.w.queue.fixes) == 1


async def test_payme_transaction_lives_12_hours(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        old = round(time.time() * 1000) - 43_200_001
        assert code(await c.create(order_id, time=old)) == -31008
        await c.create(order_id)
        await c.age(12.1)
        assert code(await c.payme("PerformTransaction", id="p1")) == -31008
        status = (await c.payme("CheckTransaction", id="p1"))["result"]
        assert (status["state"], status["reason"]) == (-1, 4)
        # The order can be paid again.
        assert (await c.create(order_id, "p2"))["result"]["state"] == 1


async def test_payme_money_is_not_taken_for_a_deleted_work(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        await c.create(order_id)
        [(document_id,)] = await c.rows("SELECT document_id FROM orders")
        await c.w.checks.delete(document_id)
        assert code(await c.payme("PerformTransaction", id="p1")) == -31008
        assert c.w.queue.fixes == []


async def test_payme_fiscal_data_is_sent_only_when_it_is_complete(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        fiscal = Fiscal(ikpu="123", package_code="456", vat_percent=12)
        c.w.payme._tariffs = c.w.tariffs.model_copy(update={"fiscal": fiscal})
        values = {"amount": TIYIN, "account": {"order_id": str(order_id)}}
        [item] = (await c.payme("CheckPerformTransaction", **values))["result"]["detail"]["items"]
        assert (item["price"], item["code"], item["vat_percent"]) == (TIYIN, "123", 12)


# Both


def test_payment_links():
    click = ClickProvider(None, 11, 22, "key")
    link = urlsplit(click.create_link(5, PRICE, "https://t.me/b", "uz"))
    assert link.netloc == "my.click.uz"
    assert parse_qs(link.query) == {
        "service_id": ["11"],
        "merchant_id": ["22"],
        "amount": ["49000.00"],
        "transaction_param": ["5"],
        "return_url": ["https://t.me/b"],
    }
    for test_mode, host in ((True, "test.paycom.uz"), (False, "checkout.paycom.uz")):
        provider = PaymeProvider(None, None, "desk", "Login", "key", test_mode)
        link = urlsplit(provider.create_link(5, PRICE, "https://t.me/b", "ru"))
        assert link.netloc == host
        params = base64.b64decode(link.path[1:]).decode()
        assert params == "m=desk;ac.order_id=5;a=4900000;l=ru;c=https://t.me/b"


async def test_http_limits_and_failures(database, caplog):
    async with client(database) as c:
        huge = b"x" * (MAX_BODY_BYTES + 1)
        for path in ("click/prepare", "payme"):
            assert (await c.raw("POST", f"/payments/{path}", content=huge)).status_code == 413
        assert (await c.raw("GET", "/payments/click/prepare")).status_code == 405

        async def broken(request):
            raise RuntimeError("secret-detail")

        c.w.click.handle_callback = c.w.payme.handle_callback = broken
        # CLICK repeats the request, Payme understands only its own code.
        assert (await c.raw("POST", "/payments/click/complete")).status_code == 500
        response = await c.raw("POST", "/payments/payme")
        assert response.status_code == 200 and code(response.json()) == -32400
        assert "secret-detail" not in caplog.text + response.text

        c._http._transport.app.state.payment_providers = {}
        for path in ("click/prepare", "payme"):
            assert (await c.raw("POST", f"/payments/{path}")).status_code == 404


async def test_database_allows_one_paid_payment(database):
    async with client(database) as c:
        order_id = await c.w.new_order()
        await c.w.pay(order_id)
        with pytest.raises(IntegrityError):
            async with c.w.sessions.begin() as session:
                session.add(
                    Payment(
                        order_id=order_id,
                        provider="x",
                        transaction_id="y",
                        amount=1,
                        status="paid",
                    )
                )
