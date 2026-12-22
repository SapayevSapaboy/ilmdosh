"""Orders and paid files, from the offer to a refund."""

import asyncio
import re
import shutil
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from app.config import load_settings
from app.engine import server
from app.i18n import translate
from app.models import Order
from app.models.enums import FixStatus, NoticeKind, OrderStatus
from app.services.checks import CheckRefused
from app.services.fixes import FixRefused
from app.services.fixing import FixProcessor
from app.services.order_status import TRANSITIONS, TransitionError, change_status
from app.services.orders import OrderRefused
from app.services.payments import build_providers
from app.services.processing import EngineJob, EngineResult
from app.services.reports import TemplateSource
from app.tariffs import load_tariffs
from app.worker.engine import _files, _result
from docengine.fingerprint import SAMPLE_SIZE, fingerprint, similarity
from docengine.issues import Severity
from tests.fakes import FIXED, docx, issue, world
from tests.thesis import Thesis, config


async def rows(w, query: str) -> list:
    async with w.sessions() as session:
        return [tuple(row) for row in await session.execute(text(query))]


async def execute(w, query: str, **params) -> None:
    async with w.sessions.begin() as session:
        await session.execute(text(query), params)


async def delivered(w, telegram_id: int = 1) -> tuple[int, int]:
    """A paid order whose first file has been sent to the student."""
    order_id = await w.new_order(telegram_id)
    await w.pay(order_id, f"t{order_id}")
    await w.fixer.process(w.queue.fixes[-1])
    await w.fixes.mark_shown(w.queue.fixes[-1], FixStatus.DONE)
    return order_id, (await w.users.get(telegram_id, "uz")).id


def test_only_allowed_changes_of_status():
    for old in OrderStatus:
        for new in OrderStatus:
            order = Order(status=old, fingerprint=[1])
            if new in TRANSITIONS[old]:
                change_status(order, new)
                assert order.status == new
            else:
                with pytest.raises(TransitionError):
                    change_status(order, new)
                assert order.status == old
    with pytest.raises(TransitionError):
        change_status(Order(status="delivered"), OrderStatus.PAID)


def test_tariffs_are_in_the_settings_only():
    tariffs = load_tariffs()
    assert (tariffs.fix.price, tariffs.fix.days, tariffs.fix.uploads) == (49_000, 14, 3)
    assert (tariffs.plan.price, tariffs.plan.days, tariffs.plan.topics) == (39_000, 30, 3)
    assert (tariffs.bundle.price, tariffs.bundle.days) == (79_000, 30)
    assert not tariffs.plan.enabled and not tariffs.bundle.enabled  # Until stage 7.
    for path in Path("app").rglob("*.py"):
        code = path.read_text(encoding="utf-8")
        assert not re.search(r"\b(49|39|79)_?000\b", code), path


def test_provider_needs_all_of_its_keys():
    settings = load_settings(env_file=None).model_copy(
        update={
            "click_service_id": 1,
            "click_merchant_id": 2,
            "click_secret_key": None,
            "payme_merchant_id": None,
        }
    )
    assert build_providers(settings, None, load_tariffs()) == {}


async def test_order_is_offered_only_when_something_can_be_fixed(database):
    async with world(database) as w:
        await w.new_order()
        view = await w.checks.view(1)
        assert w.orders.offered(view)
        manual = [issue(auto_fixable=False), issue(severity=Severity.INFO)]
        assert not w.orders.offered(replace(view, issues=manual))
        assert w.orders.offered(replace(view, source=replace(view.source, common=True)))
        assert not w.orders.offered(replace(view, status="failed"))


async def test_one_order_per_work(database):
    async with world(database) as w:
        order_id = await w.new_order()
        view, user_id = await w.checks.view(1), (await w.users.get(1, "uz")).id
        created = await asyncio.gather(*(w.orders.create(view, user_id) for _ in range(4)))
        assert {order.id for order in created} == {order_id}
        stranger = (await w.users.get(2, "uz")).id
        with pytest.raises(OrderRefused, match="gone"):
            await w.orders.create(view, stranger)

        # An offer that is over is replaced by a new one.
        await execute(w, "UPDATE orders SET expires_at = now() - interval '1 minute'")
        assert (await w.orders.create(view, user_id)).id != order_id
        await w.orders.expire()
        assert await rows(w, "SELECT status FROM orders ORDER BY id") == [
            ("expired",),
            ("created",),
        ]
        await w.pay(order_id + 1)
        with pytest.raises(OrderRefused, match="bought"):
            await w.orders.create(view, user_id)


async def test_offer_is_not_closed_during_a_payment(database):
    async with world(database) as w:
        order_id = await w.new_order()
        price = w.tariffs.fix.price
        await w.payments.begin("test", "t1", order_id, price, exclusive=False)
        await execute(w, "UPDATE orders SET expires_at = now() - interval '1 minute'")
        await w.orders.expire()
        assert await rows(w, "SELECT status FROM orders") == [("created",)]
        await execute(w, "UPDATE payments SET created_at = now() - interval '13 hours'")
        await w.orders.expire()
        assert await rows(w, "SELECT status FROM orders") == [("expired",)]
        # Late money still opens the order.
        await w.payments.complete("test", "t1", money_taken=True)
        assert await rows(w, "SELECT status FROM orders") == [("paid",)]


async def test_paid_file_is_fixed_and_delivered(database):
    async with world(database) as w:
        order_id = await w.new_order()
        await w.pay(order_id)
        [fix_id] = w.queue.fixes
        await asyncio.gather(w.fixer.process(fix_id), w.orders.expire())
        await w.fixer.process(fix_id)
        [job] = w.fix_engine.jobs
        assert job.fix and job.data == b"file" and job.fingerprint is None
        view = await w.fixes.view(fix_id)
        assert (view.status, view.fixed_count, view.remaining_count) == ("done", 5, 2)
        assert await w.fixes.files(view) == (b"PK fixed", b"PK changes")
        assert await rows(w, "SELECT status, fingerprint FROM orders") == [("paid", [1, 2, 3])]
        assert await w.fixes.not_shown() == [fix_id]
        await w.fixes.mark_shown(fix_id, FixStatus.DONE)
        assert await w.fixes.not_shown() == []
        assert await rows(w, "SELECT status FROM orders") == [("delivered",)]


async def test_new_versions_are_limited(database):
    async with world(database) as w:
        order_id, user_id = await delivered(w)
        stranger = (await w.users.get(2, "uz")).id
        with pytest.raises(FixRefused, match="closed"):
            await w.fixes.submit(order_id, stranger, 9, b"v2")

        async def send():
            return await w.fixes.submit(order_id, user_id, 9, b"v2")

        results = await asyncio.gather(*(send() for _ in range(3)), return_exceptions=True)
        assert sorted(str(r) for r in results if isinstance(r, FixRefused)) == ["active"] * 2
        w.fix_engine.result = replace(FIXED, similarity=0.9, fixed_count=0)
        await w.fixer.process(w.queue.fixes[-1])
        assert w.fix_engine.jobs[-1].fingerprint == [1, 2, 3]
        # Another version may already be good: that is not an error.
        assert (await w.fixes.view(w.queue.fixes[-1])).status == "done"
        for _ in range(2):
            await w.fixer.process(await send())
        with pytest.raises(FixRefused, match="closed"):
            await send()
        assert await rows(w, "SELECT attempts_left FROM orders") == [(0,)]


async def test_new_versions_are_accepted_until_the_end_of_the_period(database):
    async with world(database) as w:
        order_id, user_id = await delivered(w)
        [(left,)] = await rows(w, "SELECT expires_at - now() FROM orders")
        assert timedelta(days=13, hours=23) < left <= timedelta(days=14)
        await execute(w, "UPDATE orders SET expires_at = now() - interval '1 minute'")
        with pytest.raises(FixRefused, match="closed"):
            await w.fixes.submit(order_id, user_id, 9, b"v2")
        await w.orders.expire()
        # Hashes of the work are not kept longer than needed.
        assert await rows(w, "SELECT status, fingerprint FROM orders") == [("expired", None)]


@pytest.mark.parametrize("approve", [True, False])
async def test_other_work_waits_for_the_administrator(database, approve):
    async with world(database) as w:
        order_id, user_id = await delivered(w)
        fix_id = await w.fixes.submit(order_id, user_id, 9, b"other")
        w.fix_engine.result = replace(FIXED, similarity=0.1)
        await w.fixer.process(fix_id)
        assert (await w.fixes.view(fix_id)).status == "review"
        [notice_id] = await w.notices.unsent(with_admin=True)
        assert await w.notices.unsent(with_admin=False) == []
        notice = await w.notices.view(notice_id)
        assert (notice.kind, notice.fix_id, notice.similarity) == ("admin_review", fix_id, 0.1)
        with pytest.raises(FixRefused, match="active"):
            await w.fixes.submit(order_id, user_id, 9, b"v3")

        files = len(w.storage.files)
        assert await w.fixes.decide(fix_id, approve, "admin")
        assert not await w.fixes.decide(fix_id, not approve, "admin")
        view = await w.fixes.view(fix_id)
        if approve:
            assert (view.status, view.order.attempts_left) == ("done", 2)
            assert len(w.storage.files) == files
        else:
            assert (view.status, view.error, view.order.attempts_left) == (
                "failed",
                "other_work",
                3,
            )
            assert len(w.storage.files) == files - 2
        assert len(await rows(w, "SELECT 1 FROM audit_log")) == 1


@pytest.mark.parametrize("failure", ["integrity", "nothing_fixed"])
async def test_unfixable_paid_file_waits_for_a_refund(database, failure):
    async with world(database) as w:
        order_id = await w.new_order()
        await w.pay(order_id)
        wrong = {"integrity": EngineResult(error="integrity"), "nothing_fixed": EngineResult()}
        w.fix_engine.result = wrong[failure]
        await w.fixer.process(w.queue.fixes[0])
        assert (await w.fixes.view(w.queue.fixes[0])).error == failure
        assert await rows(w, "SELECT status FROM orders") == [("refund_pending",)]
        assert await rows(w, "SELECT status FROM payments") == [("refund_pending",)]
        assert await rows(w, "SELECT kind FROM notices") == [("admin_refund",)]


async def test_temporary_errors_are_repeated_once(database, caplog):
    async with world(database) as w:
        order_id = await w.new_order()
        await w.pay(order_id)
        [fix_id] = w.queue.fixes
        w.fix_engine.result = RuntimeError("dissertation words")
        await w.fixer.process(fix_id)
        assert (await w.fixes.view(fix_id)).status == "queued"
        await execute(w, "UPDATE fixes SET created_at = now() - interval '1 hour'")
        await w.fixer.recover()
        assert w.queue.fixes == [fix_id, fix_id]
        await w.fixer.process(fix_id)
        assert (await w.fixes.view(fix_id)).error == "internal"
        assert await rows(w, "SELECT status FROM orders") == [("refund_pending",)]
        assert "dissertation words" not in caplog.text


async def test_failed_new_version_is_not_counted(database):
    async with world(database) as w:
        order_id, user_id = await delivered(w)
        fix_id = await w.fixes.submit(order_id, user_id, 9, b"v2")
        w.fix_engine.result = EngineResult(error="encrypted")
        await w.fixer.process(fix_id)
        view = await w.fixes.view(fix_id)
        assert (view.error, view.order.attempts_left) == ("encrypted", 3)
        assert view.order.status == "delivered"

        w.storage.broken = True
        with pytest.raises(OSError):
            await w.fixes.submit(order_id, user_id, 9, b"v3")
        w.storage.broken = False
        assert await rows(w, "SELECT attempts_left FROM orders") == [(3,)]
        assert await rows(w, "SELECT count(*) FROM documents") == [(2,)]


async def test_abandoned_fix_and_timeout(database):
    async with world(database) as w:
        order_id = await w.new_order()
        await w.pay(order_id)
        [fix_id] = w.queue.fixes

        async def slow(job):
            await asyncio.sleep(60)

        fixer = FixProcessor(w.sessions, w.storage, w.queue, slow, True, timeout=0.05)
        await fixer.process(fix_id)
        assert await rows(w, "SELECT status, tries FROM fixes") == [("queued", 1)]
        query = "UPDATE fixes SET status = 'running', tries = 2, started_at = '2026-01-01'"
        await execute(w, query)
        await fixer.recover()
        assert (await w.fixes.view(fix_id)).error == "timeout"


async def test_money_returned_during_the_fixing(database):
    async with world(database) as w:
        order_id = await w.new_order()
        await w.pay(order_id)
        [fix_id] = w.queue.fixes

        async def engine(job):
            await w.payments.cancel("test", "t1")
            return FIXED

        await FixProcessor(w.sessions, w.storage, w.queue, engine, True).process(fix_id)
        view = await w.fixes.view(fix_id)
        assert (view.status, view.error, view.order.status) == ("failed", "refunded", "refunded")
        assert not [key for key in w.storage.files if "fixed" in key or "changes" in key]


async def test_deletion_of_bought_works(database):
    async with world(database) as w:
        order_id, user_id = await delivered(w)
        [(document_id,)] = await rows(w, "SELECT document_id FROM orders")
        fix_id = await w.fixes.submit(order_id, user_id, 9, b"v2")
        with pytest.raises(CheckRefused, match="fixing"):
            await w.fixes.delete_files(order_id, user_id)
        await execute(w, "UPDATE documents SET delete_at = now()")
        await w.checks.purge()  # The file that is being fixed is left for the next time.
        assert await rows(w, "SELECT document_id FROM fixes") != [(document_id,)]
        await w.fixer.process(fix_id)
        assert not await w.fixes.delete_files(order_id, user_id + 1)
        assert await w.fixes.delete_files(order_id, user_id)
        assert w.storage.files == {}
        assert await rows(w, "SELECT status, document_id FROM orders") == [("delivered", None)]
        # The payment itself is kept for accounting.
        assert await rows(w, "SELECT status FROM payments") == [("paid",)]


# The free file


async def test_free_file_is_given_once(database):
    async with world(database) as w:
        view, user_id = await w.checked()
        assert not await w.orders.free_offered(view)  # It is turned off.
        with pytest.raises(OrderRefused):
            await w.orders.open_free(view, user_id, 7)
        w.offer_free()
        assert await w.orders.free_offered(view)
        stranger = (await w.users.get(2, "uz")).id
        with pytest.raises(OrderRefused) as refused:
            await w.orders.open_free(view, stranger, 7)
        assert refused.value.code == "gone"

        other, _ = await w.checked()
        results = await asyncio.gather(
            *(w.orders.open_free(v, user_id, 7) for v in (view, other, view)),
            return_exceptions=True,
        )
        [fix_id] = [r for r in results if isinstance(r, int)]
        assert {r.code for r in results if r is not fix_id} == {"free_used"}
        await w.fixer.process(fix_id)
        await w.fixes.mark_shown(fix_id, FixStatus.DONE)
        [order] = await w.orders.opened(user_id)
        assert order.is_free and order.status == "delivered" and not order.accepts_files
        assert await w.fixes.latest(order.id, user_id)
        # It is not a sale.
        assert await rows(w, "SELECT price, paid_at FROM orders") == [(0, None)]
        assert await rows(w, "SELECT count(*) FROM payments") == [(0,)]

        # Deleting the work does not give another chance.
        for document_id in (view.document_id, other.document_id):
            await w.checks.delete(document_id, user_id)
        await w.redis.flushdb()  # The free checks of the next day.
        again, _ = await w.checked()
        assert not await w.orders.free_offered(again)
        assert (await w.orders.create(again, user_id)).price == w.tariffs.fix.price


async def test_failed_free_file_keeps_the_chance(database):
    async with world(database) as w:
        w.offer_free()
        view, user_id = await w.checked()
        fix_id = await w.orders.open_free(view, user_id, 7)
        w.fix_engine.result = EngineResult(error="integrity")
        await w.fixer.process(fix_id)
        assert await rows(w, "SELECT status FROM orders") == [("cancelled",)]
        # No money has been taken, so nobody is asked to return it.
        assert await rows(w, "SELECT count(*) FROM notices") == [(0,)]
        assert await w.orders.opened(user_id) == []
        # The same file would fail again, another one may be tried.
        assert not await w.orders.free_offered(view)
        other, _ = await w.checked()
        assert await w.orders.free_offered(other)
        w.fix_engine.result = FIXED
        fix_id = await w.orders.open_free(other, user_id, 7)
        await w.fixer.process(fix_id)
        assert (await w.fixes.view(fix_id)).status == "done"


async def test_every_text_exists():
    codes = ["nothing_fixed", "refunded", "other_work", "integrity"]
    keys = [f"error.{code}" for code in codes] + [f"notice.{kind.value}" for kind in NoticeKind]
    keys += [f"bot.order_{code}" for code in ("gone", "bought", "nothing", "free_used")]
    keys += [f"bot.upload_{code}" for code in ("closed", "active")]
    paid = set(OrderStatus) - {OrderStatus.CREATED, OrderStatus.CANCELLED}
    keys += [f"bot.order_{status.value}" for status in paid]
    for key in keys:
        assert translate(key, "uz") != translate(key, "ru")


def test_versions_of_one_work_are_recognised():
    def work(prefix: str, count: int = 400) -> bytes:
        thesis = Thesis()
        for i in range(count):
            # Letters only: numbers are ignored on purpose.
            word = "".join(chr(97 + int(digit)) for digit in str(i))
            thesis.body(f"{prefix}{word} haqida {prefix}{word}da yozilgan {prefix}{word} gap")
        return thesis.build()

    first, longer, other = work("olma"), work("olma", 440), work("nok")
    known = fingerprint(first)
    assert len(known) == SAMPLE_SIZE and known == fingerprint(first)
    assert similarity(first, known) == 1
    assert similarity(longer, known) > 0.9
    assert similarity(other, known) < 0.2
    assert similarity(first, []) == 0


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice is not installed")
async def test_real_engine_fixes_a_file():
    data = docx("Bir necha so'zdan iborat oddiy matn.")
    source = TemplateSource("Test universiteti", "Nizom", date(2025, 1, 1), True)
    job = EngineJob(data, config(), source, "uz", fix=True)
    first, second = await asyncio.gather(
        server.run(_files(job)), server.run(_files(replace(job, fingerprint=fingerprint(data))))
    )
    first, second = _result(first), _result(second)
    assert first.error is None and first.fixed_count > 0 and first.similarity is None
    assert first.fixed.startswith(b"PK") and first.changes.startswith(b"PK")
    assert first.fingerprint == fingerprint(data)
    assert second.similarity == 1
