"""Orders, errors, files of students and statistics in the panel."""

import json
import re
from dataclasses import replace
from datetime import timedelta

import pytest

from app.i18n import LOCALES_DIR, load_locale
from app.models.enums import (
    AccessStatus,
    AdminRole,
    CheckStatus,
    FixStatus,
    OrderStatus,
    PaymentStatus,
    RequestStatus,
    TemplateStatus,
    UniversityType,
)
from app.services.access import KINDS, REASONS
from app.services.admin.overview import ERROR_FILTERS, WorkFilter
from app.services.limits import today
from app.services.processing import EngineResult
from app.services.refused import Refused
from tests.fakes import FIXED
from tests.panel import panel, plain

BROKEN = EngineResult(error="integrity", detail="text_changed")


async def failed_first(p, telegram_id: int = 1, transaction_id: str = "t1") -> int:
    """A paid file that could not be fixed: the money waits to be returned."""
    order_id = await p.w.new_order(telegram_id)
    await p.w.pay(order_id, transaction_id)
    p.w.fix_engine.result = BROKEN
    await p.w.fixer.process(1)
    return order_id


# Orders and payments


async def test_orders_are_found(database):
    async with panel(database) as p:
        operator = await p.entered("op", AdminRole.OPERATOR)
        await p.w.new_order(telegram_id=111222333)
        await failed_first(p, 444555666, "tx-2")

        async def found(**query) -> list[str]:
            page = await operator.get("/orders", **query)
            return re.findall(r'href="/admin/orders/(\d+)"', page.text)

        assert await found() == ["2", "1"]
        assert await found(q="№1") == await found(q="111222333") == ["1"]
        assert await found(q="tx-2") == await found(status="refunds") == ["2"]
        assert await found(status="refund_pending") == ["2"]
        assert await found(status="created") == ["1"]
        assert await found(q="yo'q") == await found(status="reviews") == []
        assert await found(q="9" * 30) == await found(provider="click") == []
        day = today()
        assert await found(start=str(day), end=str(day)) == ["2", "1"]
        assert await found(end=str(day - timedelta(days=1))) == []
        # Unknown values do not break the page.
        assert await found(status="x", provider="y", start="z") == ["2", "1"]

        await p.change(
            "INSERT INTO orders (user_id, tariff, price) "
            "SELECT 1, 'fix', 1000 FROM generate_series(1, 30)"
        )
        assert len(await found()) == 30 and await found(page=2) == ["2", "1"]


# Works


async def test_users_are_listed_for_the_administrator(database):
    async with panel(database) as p:
        w, boss = p.w, await p.entered("boss", AdminRole.ADMIN)
        for telegram_id in (111, 222, 333):
            await w.users.get(telegram_id, "uz")
        await w.users.give_consent(1, "ali_m")
        await w.users.give_consent(2, "vali_100%")
        await w.users.set_left(333, True)

        async def found(**query) -> list[str]:
            page = await boss.get("/users", **query)
            assert page.status_code == 200
            return re.findall(r"<td>(\d+)</td>", page.text)

        assert await found() == ["333", "222", "111"]
        assert await found(q="@ALI_M") == await found(q="111") == ["111"]
        assert await found(q="li_") == ["222", "111"]
        assert await found(q="100%") == ["222"] and await found(q="%") == ["222"]
        assert await found(q="yo'q") == []
        assert await found(state="left") == ["333"]
        assert await found(state="active") == (await found(state="x"))[1:] == ["222", "111"]
        page = plain(await boss.get("/users"))
        assert "Jami 3" in page and "Faol 2" in page and "Botni to'xtatgan 1" in page
        assert "@ali_m" in page and "da to'xtatgan" in page
        await w.users.set_left(333, False)
        assert "rozilik bermagan" in plain(await boss.get("/users"))
        await p.change(
            "INSERT INTO users (telegram_id) SELECT 1000 + n FROM generate_series(1, 30) AS n"
        )
        assert len(await found()) == 30 and await found(page=2) == ["333", "222", "111"]


async def test_works_are_found(database):
    async with panel(database) as p:
        w, operator = p.w, await p.entered("op", AdminRole.OPERATOR)
        order_id = await w.new_order(111222333)
        await w.pay(order_id)
        await w.fixer.process(1)
        w.engine.result = EngineResult(error="internal")
        student = await w.users.get(444555666, "uz")
        await w.processor.process(await w.checks.submit(student.id, 1, 5, b"file"))

        async def found(**query) -> list[str]:
            page = await operator.get("/documents", **query)
            assert page.status_code == 200
            return re.findall(r'href="/admin/documents/(\d+)"', page.text)

        assert await found() == ["2", "1"]
        assert await found(q="№1") == await found(q="111222333") == ["1"]
        assert await found(status="failed") == await found(q="444555666") == ["2"]
        assert await found(status="done") == ["1"]
        assert (
            await found(q="yo'q") == await found(q="9" * 30) == await found(status="queued") == []
        )
        day = today()
        assert await found(start=str(day), end=str(day)) == ["2", "1"]
        assert await found(end=str(day - timedelta(days=1))) == []
        # Unknown values do not break the page.
        assert await found(status="x", start="z") == ["2", "1"]
        rows, more = await p.app.state.panel.overview.works(WorkFilter())
        assert [(r.id, r.status, r.fixed) for r in rows] == [
            (2, "failed", False),
            (1, "done", True),
        ]
        assert not more

        await w.checks.delete(2)
        assert await found() == ["1"]
        await p.change(
            "INSERT INTO documents (user_id, template_id, file_key, delete_at) "
            "SELECT 1, 1, 'documents/x/source', now() FROM generate_series(1, 30)"
        )
        assert len(await found()) == 30 and await found(page=2) == ["1"]


async def test_refund_is_marked_once(database):
    async with panel(database) as p:
        order_id = await failed_first(p)
        operator, boss = await p.entered("op", AdminRole.OPERATOR), await p.entered()
        assert "1" in plain(await boss.get("")).split("to'lovlar")[1][:4]
        assert "Qaytarishni admin belgilaydi" in plain(await operator.get(f"/orders/{order_id}"))
        answer = await boss.post("/payments/1/refunded", order_id=order_id)
        assert answer.status_code == 409  # The box is not ticked.
        form = {"order_id": order_id, "sure": "yes"}
        assert "10 daqiqadan keyin" in plain(await boss.post("/payments/1/refunded", **form))
        assert "avval hal qilingan" in plain(await boss.post("/payments/1/refunded", **form))
        rows = await p.rows("SELECT actor, action FROM audit_log WHERE object_type = 'payment'")
        assert rows == [("panel:boss", "payment.refunded")]
        assert await p.rows("SELECT status FROM orders") == [("refunded",)]


async def test_refund_mark_is_undone_before_the_student_is_told(database):
    async with panel(database) as p:
        w, order_id = p.w, await failed_first(p)
        operator, boss = await p.entered("op", AdminRole.OPERATOR), await p.entered()
        form = {"order_id": order_id, "sure": "yes"}
        await boss.post("/payments/1/refunded", **form)

        # The student is not told during the first minutes.
        assert await student_notices(w) == []
        assert "Bekor qilish" in plain(await boss.get(f"/orders/{order_id}"))
        assert "Bekor qilish" not in plain(await operator.get(f"/orders/{order_id}"))
        assert "faqat admin" in plain(await operator.post("/payments/1/undo", order_id=order_id))
        page = await boss.post("/payments/1/undo", order_id=order_id)
        assert "talabaga hech narsa yuborilmadi" in plain(page)
        assert await p.rows("SELECT status, cancelled_at FROM payments") == [
            ("refund_pending", None)
        ]
        assert await p.rows("SELECT status FROM orders") == [("refund_pending",)]
        assert await p.rows("SELECT kind FROM notices WHERE kind = 'student_refunded'") == []
        assert "Qaytarildi deb belgilash" in plain(page)
        assert "avval hal qilingan" not in plain(page)

        # Marked again, and the time has passed: the student is told and it stays.
        await boss.post("/payments/1/refunded", **form)
        await p.change("UPDATE notices SET send_after = now() - interval '1 second'")
        assert len(await student_notices(w)) == 1
        assert "Bekor qilish" not in plain(await boss.get(f"/orders/{order_id}"))
        assert "Bekor qilib bo'lmaydi" in plain(
            await boss.post("/payments/1/undo", order_id=order_id)
        )
        assert await p.rows("SELECT status FROM orders") == [("refunded",)]
        rows = await p.rows("SELECT action FROM audit_log WHERE object_type = 'payment'")
        assert rows == [("payment.refunded",), ("payment.refund_undone",), ("payment.refunded",)]


async def student_notices(w) -> list[str]:
    found = [await w.notices.view(i) for i in await w.notices.unsent(with_admin=False)]
    return [view.kind for view in found if view.kind == "student_refunded"]


async def test_review_is_decided(database):
    async with panel(database) as p:
        w, boss = p.w, await p.entered()
        order_id = await w.new_order()
        await w.pay(order_id)
        await w.fixer.process(1)
        await w.fixes.mark_shown(1, FixStatus.DONE)
        w.fix_engine.result = EngineResult(
            fixed=b"PK", changes=b"PK", fixed_count=1, similarity=0.1
        )
        fix_id = await w.fixes.submit(order_id, 1, 5, b"other")
        await w.fixer.process(fix_id)
        assert "10%" in plain(await boss.get(f"/orders/{order_id}"))
        # The file is deleted when rejected, so the box must be ticked.
        page = await boss.post(f"/fixes/{fix_id}/decide", decision="reject", order_id=order_id)
        assert page.status_code == 409
        assert await p.rows(f"SELECT status FROM fixes WHERE id = {fix_id}") == [("review",)]
        page = await boss.post(
            f"/fixes/{fix_id}/decide", decision="reject", order_id=order_id, sure="yes"
        )
        assert "Qaror saqlandi" in plain(page)
        assert await p.rows(f"SELECT error FROM fixes WHERE id = {fix_id}") == [("other_work",)]
        # A decision is not an error, so it cannot be repeated.
        assert "Bunday xato yo'q" in plain(await boss.get("/errors", kind="all"))
        with pytest.raises(Refused):
            await w.fixes.restart(fix_id, "x", may_reopen=True)


# Errors


async def test_failed_check_is_repeated(database):
    async with panel(database) as p:
        w, operator = p.w, await p.entered("op", AdminRole.OPERATOR)
        user = await w.users.get(1, "uz")
        template_id = await w.add_template("Birinchi")
        good = w.engine.result
        for number, result in enumerate(
            (EngineResult(error="internal", detail="KeyError at pages.py:7"), BROKEN), 1
        ):
            w.engine.result = result
            await w.processor.process(
                await w.checks.submit(user.id, template_id, 50 + number, b"file")
            )
        page = plain(await operator.get("/errors"))
        assert "KeyError at pages.py:7" in page and "text_changed" in page
        assert "KeyError" not in plain(await operator.get("/errors", kind="integrity"))
        left = await w.limit.left(user.id)

        await w.checks.mark_shown(1, CheckStatus.FAILED)
        page = await operator.post("/checks/1/restart", document_id="1")
        assert "Qayta boshlandi" in plain(page) and w.queue.ids[-1] == 1
        assert "Qayta boshlab bo'lmaydi" in plain(
            await operator.post("/checks/1/restart", document_id="1")
        )
        w.engine.result = good
        await w.processor.process(1)
        view = await w.checks.view(1)
        # The same message of the student shows the result, and the limit is not used.
        assert (view.status, view.message_id, view.error) == (CheckStatus.DONE, 51, None)
        assert 1 in await w.checks.not_shown() and await w.limit.left(user.id) == left
        assert "check.restarted" in await p.actions()


async def test_stuck_works_are_shown(database):
    async with panel(database) as p:
        w, boss = p.w, await p.entered()
        user = await w.users.get(1, "uz")
        await w.checks.submit(user.id, await w.add_template("Birinchi"), 5, b"file")
        assert "Bunday xato yo'q" in plain(await boss.get("/errors", kind="stuck"))
        await p.change("UPDATE checks SET created_at = now() - interval '11 minutes'")
        page = plain(await boss.get("/errors", kind="stuck"))
        assert "Tekshiruv №1" in page and "mumkin emas" in page


async def test_paid_file_is_repeated_instead_of_a_refund(database):
    async with panel(database) as p:
        w, order_id = p.w, await failed_first(p)
        operator, boss = await p.entered("op", AdminRole.OPERATOR), await p.entered()
        assert "faqat admin" in plain(await operator.get("/errors"))
        form = {"document_id": "1", "first": "yes"}
        assert "faqat admin" in plain(await operator.post("/fixes/1/restart", sure="yes", **form))
        assert (await boss.post("/fixes/1/restart", **form)).status_code == 409

        assert len(await w.notices.unsent(with_admin=True)) == 1
        await boss.post("/fixes/1/restart", sure="yes", **form)
        # Nobody is asked to return the money any more.
        assert await w.notices.unsent(with_admin=True) == []
        assert await p.rows("SELECT status FROM payments") == [("paid",)]
        w.fix_engine.result = FIXED
        await w.fixer.process(1)
        await w.fixes.mark_shown(1, FixStatus.DONE)
        assert await p.rows("SELECT status, attempts_left FROM orders") == [
            ("delivered", w.tariffs.fix.uploads)
        ]
        assert order_id and w.queue.fixes == [1, 1]


async def test_returned_money_cannot_be_used_again(database):
    async with panel(database) as p:
        await failed_first(p)
        boss = await p.entered()
        await p.w.payments.mark_refunded(1, "x")
        page = await boss.post("/fixes/1/restart", document_id="1", first="yes", sure="yes")
        assert "Qayta boshlab bo'lmaydi" in plain(page)
        assert await p.rows("SELECT status FROM orders") == [("refunded",)]


async def test_second_payment_is_still_returned(database):
    async with panel(database) as p:
        w, order_id = p.w, await p.w.new_order()
        price = w.tariffs.fix.price
        for name in ("a", "b"):
            await w.payments.begin("test", name, order_id, price, exclusive=False)
        for name in ("a", "b"):
            await w.payments.complete("test", name, money_taken=True)
        w.fix_engine.result = BROKEN
        await w.fixer.process(1)
        await w.fixes.restart(1, "x", may_reopen=True)
        rows = await p.rows("SELECT transaction_id, status FROM payments ORDER BY id")
        assert rows == [("a", "paid"), ("b", "refund_pending")]


async def test_new_version_is_repeated_with_its_attempt(database):
    async with panel(database) as p:
        w, operator = p.w, await p.entered("op", AdminRole.OPERATOR)
        order_id = await w.new_order()
        await w.pay(order_id)
        await w.fixer.process(1)
        await w.fixes.mark_shown(1, FixStatus.DONE)
        uploads = w.tariffs.fix.uploads
        w.fix_engine.result = BROKEN
        fix_id = await w.fixes.submit(order_id, 1, 5, b"new")
        await w.fixer.process(fix_id)
        left = "SELECT attempts_left FROM orders"
        assert await p.rows(left) == [(uploads,)]
        await operator.post(f"/fixes/{fix_id}/restart", document_id="2")
        assert await p.rows(left) == [(uploads - 1,)]
        assert "Qayta boshlab bo'lmaydi" in plain(
            await operator.post(f"/fixes/{fix_id}/restart", document_id="2")
        )


# Files of students


async def test_file_is_opened_only_with_permission(database):
    async with panel(database) as p:
        w, operator = p.w, await p.entered("op", AdminRole.OPERATOR)
        await w.new_order()

        async def opened(kind="source"):
            return await operator.post("/documents/1/open", kind=kind)

        assert (await opened()).status_code == 409
        page = await operator.post("/documents/1/ask", reason="error")
        assert "talaba hali javob bermagan" in plain(page)
        assert (await opened()).status_code == 409
        assert "avval so'ralgan" in plain(await operator.post("/documents/1/ask", reason="quality"))
        # Only the owner answers.
        stranger = await w.users.get(2, "uz")
        assert await p.access.answer(1, stranger.id, True) is None
        assert (await opened()).status_code == 409

        assert await p.access.answer(1, 1, True) == AccessStatus.ALLOWED
        answer = await opened()
        assert answer.content == b"file"
        assert answer.headers["content-disposition"].startswith("attachment")
        assert (await opened("report")).content == b"%PDF-report"
        assert (await opened("fixed")).status_code == 409
        assert (await opened("other")).status_code == 422
        rows = await p.rows(
            "SELECT actor, action, object_id FROM audit_log WHERE action LIKE 'file%'"
        )
        assert rows == [
            ("panel:op", "file.asked", "1"),
            ("user:1", "file.allowed", "1"),
            ("panel:op", "file.opened.source", "1"),
            ("panel:op", "file.opened.report", "1"),
        ]

        await p.access.answer(1, 1, False)
        assert (await opened()).status_code == 409
        assert await p.access.answer(1, 1, True) == AccessStatus.DENIED
        assert "qayta so'rab bo'lmaydi" in plain(await operator.get("/documents/1"))
        assert "avval so'ralgan" in plain(await operator.post("/documents/1/ask", reason="error"))


async def test_complaint_leads_to_the_work(database):
    async with panel(database) as p:
        operator = await p.entered("op", AdminRole.OPERATOR)
        assert "Shikoyat yo'q" in plain(await operator.get("/complaints"))
        await p.w.new_order(telegram_id=111)
        await p.w.checks.complain(1, 1, "15-bet <b>raqami</b> to'g'ri")
        assert "Natijadan shikoyatlar 1" in plain(await operator.get(""))
        page = await operator.get("/complaints")
        assert 'href="/admin/documents/1"' in page.text and "<b>raqami" not in page.text
        assert "natija xato deb yozgan: 15-bet" in plain(await operator.get("/documents/1"))


async def test_home_says_what_does_not_work(database):
    class Health:
        async def check(self):
            return {"database": True, "worker": False}

    async with panel(database) as p:
        operator = await p.entered("op", AdminRole.OPERATOR)
        assert "Ishlamayapti" not in plain(await operator.get(""))
        p.app.state.panel = replace(p.app.state.panel, health=Health())
        assert "Ishlamayapti: tekshiruvchi (worker)." in plain(await operator.get(""))


async def test_permission_ends_by_itself(database):
    async with panel(database) as p:
        await p.w.new_order()
        await p.access.ask(1, "error", "panel:x")
        await p.access.answer(1, 1, True)
        await p.change("UPDATE file_access SET answered_at = now() - interval '73 hours'")
        with pytest.raises(Refused):
            await p.access.open(1, "source", None, "panel:x")
        await p.access.ask(1, "error", "panel:x")  # Can be asked again.
        # Everything about the permission is deleted with the work, except the log.
        await p.w.checks.delete(1)
        assert await p.rows("SELECT count(*) FROM file_access") == [(0,)]
        assert await p.rows("SELECT count(*) FROM notices WHERE access_id > 0") == [(0,)]
        assert "file.asked" in await p.actions()


async def test_fixed_file_is_opened(database):
    async with panel(database) as p:
        w, boss = p.w, await p.entered()
        await w.pay(await w.new_order())
        await w.fixer.process(1)
        await p.access.ask(1, "quality", "panel:boss")
        await p.access.answer(1, 1, True)
        assert "Tuzatilgan fayl №1" in plain(await boss.get("/documents/1"))
        answer = await boss.post("/documents/1/open", kind="changes", item="1")
        assert answer.content == FIXED.changes
        assert (await boss.post("/documents/1/open", kind="fixed", item="9")).status_code == 409


# Statistics


async def test_statistics(database):
    async with panel(database) as p:
        w, boss = p.w, await p.entered()
        assert "tekshiruv bo'lmagan" in plain(await boss.get("/statistics"))
        for telegram_id in (1, 2):
            await w.new_order(telegram_id)
        await w.pay(1)
        w.engine.result = EngineResult(error="internal")
        await w.processor.process(await w.checks.submit(2, 2, 5, b"file"))
        await p.change(
            "INSERT INTO ai_calls (user_id, step, provider, model, status, cost_usd) "
            "VALUES (1, 'x', 'p', 'm', 'done', 0.125), (1, 'x', 'p', 'm', 'failed', NULL)"
        )
        price = w.tariffs.fix.price
        numbers = (await p.app.state.panel.overview.statistics(7)).total
        assert (numbers.done, numbers.failed, numbers.orders) == (2, 1, 1)
        assert (numbers.revenue, numbers.refunds, numbers.conversion) == (price, 0, 50)
        assert float(numbers.ai_cost) == 0.125

        # The numbers stay when works are deleted and money is returned.
        w.fix_engine.result = BROKEN
        await w.fixer.process(1)
        await w.payments.mark_refunded(1, "x")
        for document_id in (1, 2, 3):
            await w.checks.delete(document_id)
        data = await p.app.state.panel.overview.statistics(7)
        assert (data.total.done, data.total.revenue, data.total.refunds) == (2, price, price)
        assert len(data.days) == 7 and data.days[0][0] == today()
        page = plain(await boss.get("/statistics", days=7))
        assert "50.0%" in page and "0.1" in page
        # The requirement is the same for every university, so the numbers are not split by it.
        assert "OTM" not in page and "Universitet 1" not in page


async def test_log_of_actions(database):
    async with panel(database) as p:
        boss = await p.entered()
        page = plain(await boss.get("/audit"))
        assert "panel:boss Panelga kirdi Hisob №1" in page


async def test_every_page_opens_with_data(database):
    async with panel(database) as p:
        boss = await p.entered()
        await failed_first(p)
        await p.w.users.request_template(1, "Uchinchi", None)
        await p.access.ask(1, "complaint", "panel:boss")
        for path in (
            "",
            "/templates",
            "/templates/new",
            "/templates/new?university=1",
            "/universities/0",
            "/universities/1",
            "/templates/1",
            "/templates/1/edit",
            "/requests?status=all",
            "/requests/1",
            "/orders",
            "/orders/1",
            "/errors?kind=all",
            "/complaints",
            "/documents",
            "/documents/1",
            "/statistics",
            "/audit",
        ):
            assert (await boss.get(path)).status_code == 200, path
        for path in ("/universities/9", "/templates/9", "/requests/9", "/orders/9", "/documents/9"):
            assert (await boss.get(path)).status_code == 404, path


def test_every_code_has_a_text():
    texts = json.loads((LOCALES_DIR / "admin.json").read_text(encoding="utf-8"))
    for prefix, values in {
        "role": AdminRole,
        "university_type": UniversityType,
        "template_status": TemplateStatus,
        "check_status": CheckStatus,
        "fix_status": FixStatus,
        "request_status": RequestStatus,
        "order_status": OrderStatus,
        "payment_status": PaymentStatus,
        "access_status": AccessStatus,
        "error_filter": ERROR_FILTERS,
        "error_note": ERROR_FILTERS,
        "action.file.opened": KINDS,
    }.items():
        assert {f"{prefix}.{value}" for value in values} <= texts.keys(), prefix
    for lang in ("uz", "ru"):
        assert {f"access_reason.{reason}" for reason in REASONS} <= load_locale(lang).keys()
    # Codes and messages that the program uses.
    root = LOCALES_DIR.parent / "app"
    code = "".join(path.read_text(encoding="utf-8") for path in root.rglob("*.py"))
    for refused in re.findall(r'\bRefused\("(\w+)"\)|refused="(\w+)"', code):
        name = "".join(refused)
        assert f"refused.{name}" in texts or name in ("active", "limit", "fixing"), name
    for action in re.findall(r'write_audit\(\s*session, [^,]+, "([\w.]+)"', code):
        assert f"action.{action}" in texts, action
