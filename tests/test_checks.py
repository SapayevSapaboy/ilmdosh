import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.models import Issue
from app.models.enums import CheckStatus
from app.services.checks import CheckRefused
from app.services.limits import FREE_CHECKS_PER_DAY
from app.services.processing import EngineResult
from docengine.issues import Severity
from docengine.package import DocumentError
from tests.fakes import SECRET_WORDS, issue, world


async def user_with_template(w, telegram_id=1):
    user = await w.users.get(telegram_id, "uz")
    return user.id, await w.add_template("Test universiteti")


async def test_check_goes_from_queue_to_report(database):
    async with world(database) as w:
        user_id, template_id = await user_with_template(w)
        check_id = await w.checks.submit(user_id, template_id, 55, b"file")
        assert w.queue.ids == [check_id]
        assert (await w.checks.view(check_id)).status == CheckStatus.QUEUED

        await w.processor.process(check_id)
        view = await w.checks.view(check_id, user_id)
        assert (view.status, view.page_count, view.issues_count) == ("done", 60, 1)
        assert await w.checks.report(view) == b"%PDF-report"
        assert view.source.university == "Test universiteti" and view.source.approved
        assert w.engine.jobs[0].data == b"file"

        # A job that is delivered twice changes nothing.
        await w.processor.process(check_id)
        assert len(w.engine.jobs) == 1


async def test_words_of_the_dissertation_are_not_stored(database):
    async with world(database) as w:
        user_id, template_id = await user_with_template(w)
        check_id = await w.checks.submit(user_id, template_id, 55, b"file")
        await w.processor.process(check_id)
        async with w.sessions() as session:
            row = (await session.scalars(select(Issue))).one()
            assert row.location == '[[1,null,"1.1"]]'
            dump = (await session.execute(text("SELECT row_to_json(i)::text FROM issues i"))).all()
        assert SECRET_WORDS not in str(dump)
        assert (await w.checks.view(check_id)).issues[0].location.page == 1


async def test_other_user_sees_and_deletes_nothing(database):
    async with world(database) as w:
        user_id, template_id = await user_with_template(w)
        stranger = (await w.users.get(2, "uz")).id
        check_id = await w.checks.submit(user_id, template_id, 55, b"file")
        await w.processor.process(check_id)
        document_id = (await w.checks.view(check_id)).document_id
        assert await w.checks.view(check_id, stranger) is None
        assert await w.checks.delete(document_id, stranger) is None
        assert not await w.checks.answer(check_id, stranger, useful=True)
        assert not await w.checks.retry(check_id, stranger, 1)
        assert await w.checks.works(stranger) == []
        assert len(w.storage.files) == 2


@pytest.mark.parametrize(
    ("failure", "code", "retryable"),
    [
        (EngineResult(error="damaged"), "damaged", False),
        (EngineResult(error="render_failed"), "render_failed", True),
        (RuntimeError(SECRET_WORDS), "internal", True),
    ],
)
async def test_failed_check_is_not_counted(database, caplog, failure, code, retryable):
    async with world(database) as w:
        user_id, template_id = await user_with_template(w)
        check_id = await w.checks.submit(user_id, template_id, 55, b"file")
        assert await w.limit.left(user_id) == 1
        good, w.engine.result = w.engine.result, failure
        await w.processor.process(check_id)
        view = await w.checks.view(check_id)
        assert (view.status, view.error, view.retryable) == ("failed", code, retryable)
        assert await w.limit.left(user_id) == 2
        assert SECRET_WORDS not in caplog.text

        w.engine.result = good
        assert await w.checks.retry(check_id, user_id, 77) is retryable
        if retryable:
            await w.processor.process(check_id)
            view = await w.checks.view(check_id)
            assert (view.status, view.error, view.message_id) == ("done", None, 77)
            assert await w.limit.left(user_id) == 1


async def test_check_is_stopped_on_timeout(database):
    async with world(database) as w:
        user_id, template_id = await user_with_template(w)
        check_id = await w.checks.submit(user_id, template_id, 55, b"file")
        stopped = asyncio.Event()

        async def slow(job):
            try:
                await asyncio.sleep(60)
            finally:
                stopped.set()

        w.engine = slow
        await w.processor_with(timeout=0.2).process(check_id)
        assert stopped.is_set()
        assert (await w.checks.view(check_id)).error == "timeout"


async def test_daily_limit_and_one_check_at_a_time(database):
    async with world(database) as w:
        w.clock.now = datetime(2026, 5, 1, 18, 59, tzinfo=UTC)  # 23:59 in Tashkent
        user_id, template_id = await user_with_template(w)

        async def check():
            check_id = await w.checks.submit(user_id, template_id, 55, b"file")
            await w.processor.process(check_id)

        first = await w.checks.submit(user_id, template_id, 55, b"file")
        with pytest.raises(CheckRefused, match="active"):
            await check()
        await w.processor.process(first)
        await check()
        with pytest.raises(CheckRefused, match="limit"):
            await check()
        # Deleting a finished work does not give a new free check.
        for view in await w.checks.works(user_id):
            await w.checks.delete(view.document_id, user_id)
        with pytest.raises(CheckRefused, match="limit"):
            await check()
        w.clock.now += timedelta(minutes=2)
        await check()


async def test_limit_is_atomic_and_failing_files_are_limited_too(database):
    async with world(database) as w:
        taken = await asyncio.gather(*(w.limit.take(1, f"file{n}") for n in range(10)))
        assert sum(taken) == 2
        attempts = 0
        while await w.limit.take(2, "broken"):
            await w.limit.give_back(2, "broken")
            attempts += 1
        assert attempts == 8


async def test_failed_upload_leaves_nothing_behind(database):
    async with world(database) as w:
        user_id, template_id = await user_with_template(w)
        w.storage.broken = True
        with pytest.raises(OSError):
            await w.checks.submit(user_id, template_id, 55, b"file")
        assert await w.checks.works(user_id) == []
        assert await w.limit.left(user_id) == 2


async def test_files_are_deleted_after_14_days(database):
    async with world(database) as w:
        user_id, template_id = await user_with_template(w)
        old = await w.checks.submit(user_id, template_id, 55, b"old")
        await w.processor.process(old)
        new = await w.checks.submit(user_id, template_id, 55, b"new")
        await w.processor.process(new)
        assert await w.checks.answer(old, user_id, useful=True)
        assert await w.checks.answer(old, user_id, would_buy=False, price=49_000)
        view = await w.checks.view(old)
        assert timedelta(days=13, hours=23) < view.delete_at - view.created_at
        assert view.delete_at - view.created_at < timedelta(days=14, minutes=1)

        assert await w.checks.purge() == 0
        async with w.sessions.begin() as session:
            query = "UPDATE documents SET delete_at = now() WHERE id = :id"
            await session.execute(text(query), {"id": view.document_id})
        assert await w.checks.purge() == 1
        assert [v.id for v in await w.checks.works(user_id)] == [new]
        assert sorted(w.storage.files.values()) == [b"%PDF-report", b"new"]
        async with w.sessions() as session:
            query = "SELECT check_id, useful, would_buy, price FROM feedback"
            # The answer stays without the work.
            assert (await session.execute(text(query))).one() == (None, True, False, 49000)
            assert await session.scalar(text("SELECT count(*) FROM issues")) == 1


async def test_work_deleted_during_the_check(database):
    async with world(database) as w:
        user_id, template_id = await user_with_template(w)
        check_id = await w.checks.submit(user_id, template_id, 55, b"file")
        result = w.engine.result

        async def engine(job):
            view = await w.checks.view(check_id)
            deleted = await w.checks.delete(view.document_id, user_id)
            assert deleted.message_ids == [55]
            return result

        w.engine = engine
        await w.processor_with().process(check_id)
        assert w.storage.files == {}
        assert await w.limit.left(user_id) == 2


async def test_lost_checks_are_recovered(database):
    async with world(database) as w:
        user_id, template_id = await user_with_template(w)
        waiting = await w.checks.submit(user_id, template_id, 55, b"file")
        w.queue.ids.clear()
        await w.processor.recover()
        assert w.queue.ids == []
        async with w.sessions.begin() as session:
            await session.execute(text("UPDATE checks SET created_at = now() - interval '3 min'"))
        await w.processor.recover()
        assert w.queue.ids == [waiting]

        async with w.sessions.begin() as session:
            query = "UPDATE checks SET status='running', started_at = now() - interval '9 min'"
            await session.execute(text(query))
        await w.processor.recover()
        view = await w.checks.view(waiting)
        assert (view.error, view.retryable) == ("timeout", True)
        assert await w.limit.left(user_id) == 2


async def test_info_is_not_counted_as_a_problem(database):
    async with world(database) as w:
        user_id, template_id = await user_with_template(w)
        w.engine.result = EngineResult(
            issues=[issue(), issue(2, severity=Severity.INFO)], report=b"r"
        )
        check_id = await w.checks.submit(user_id, template_id, 55, b"file")
        await w.processor.process(check_id)
        assert (await w.checks.view(check_id)).issues_count == 1


async def test_student_insists_that_it_is_a_dissertation(database):
    async with world(database) as w:
        user, template = await user_with_template(w)
        good, w.engine.result = w.engine.result, EngineResult(error="not_a_thesis")
        check_id = await w.checks.submit(user, template, 5, b"letter")
        await w.processor.process(check_id)
        view = await w.checks.view(check_id)
        assert view.doubtful and not view.retryable
        assert await w.limit.left(user) == FREE_CHECKS_PER_DAY
        assert w.engine.jobs[-1].confirmed is False

        w.engine.result = good
        assert await w.checks.retry(check_id, user, 5)
        await w.processor.process(check_id)
        assert w.engine.jobs[-1].confirmed is True
        assert (await w.checks.view(check_id)).status == CheckStatus.DONE


async def test_complaint_is_kept_once_and_deleted_with_the_work(database):
    async with world(database) as w:
        user, template = await user_with_template(w)
        stranger = await w.users.get(2, "uz")
        check_id = await w.checks.submit(user, template, 5, b"file")
        await w.processor.process(check_id)
        assert not await w.checks.complain(check_id, stranger.id, "x")
        assert await w.checks.complain(check_id, user, "a" * 2000)
        assert not await w.checks.complain(check_id, user, "yana")
        async with w.sessions() as session:
            assert await session.scalar(text("SELECT length(comment) FROM complaints")) == 1000
        [notice_id] = await w.notices.unsent(with_admin=True)
        view = await w.checks.view(check_id)
        assert (await w.notices.view(notice_id)).document_id == view.document_id
        await w.checks.delete(view.document_id, user)
        async with w.sessions() as session:
            for table in ("complaints", "notices"):
                assert await session.scalar(text(f"SELECT count(*) FROM {table}")) == 0


def test_every_error_code_has_a_text():
    import re
    from pathlib import Path

    from app.i18n import load_locale

    codes = {"timeout", "internal"}
    for path in Path("docengine").rglob("*.py"):
        codes |= set(re.findall(r'DocumentError\("(\w+)"', path.read_text(encoding="utf-8")))
    assert DocumentError("damaged").code in codes
    assert {f"error.{code}" for code in codes} <= load_locale("uz").keys()
