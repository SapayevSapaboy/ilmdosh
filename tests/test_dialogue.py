"""The whole dialogue with the bot, with Telegram replaced."""

from datetime import datetime, time, timedelta

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.methods import (
    CopyMessage,
    DeleteMessage,
    EditMessageText,
    SendDocument,
    SendMediaGroup,
    SendMessage,
)
from redis.asyncio import Redis
from sqlalchemy import text

from app.bot.main import build_dispatcher
from app.bot.messages import MAX_LENGTH, summary
from app.bot.plan_messages import split
from app.bot.progress import FixNotifier, NoticeNotifier, ProgressNotifier
from app.bot.report import DailyReporter, report_text
from app.config import load_settings
from app.i18n import translate
from app.models import Notice
from app.models.enums import NoticeKind
from app.repositories.limits import LimitRepository
from app.services.daily import REPORT_HOUR, DailyReportService, DayNumbers
from app.services.limits import TASHKENT, today
from app.services.processing import EngineResult
from docengine.issues import Severity
from tests.fakes import FakeTelegram, Student, buttons, issue, text_of, world
from tests.plans import TOPIC, Catalogues, FakeProvider, down, plan_service, questions, variants

ADMIN = 99


@pytest.fixture(scope="module")
def dispatcher():
    # Routers belong to one dispatcher, so the tests share it with a new student each.
    return build_dispatcher(MemoryStorage(), None, None)


@pytest.fixture(autouse=True)
def fresh_state(dispatcher):
    dispatcher.fsm.storage = MemoryStorage()


def uz(key, **params):
    return translate(key, "uz").format(**params)


def student(dispatcher, w, **options) -> Student:
    return Student(dispatcher, w.services(ADMIN), **options)


async def agree(s: Student) -> None:
    await s.write("/start")
    await s.press("lang:uz")
    await s.press("consent:1")


async def choose(s: Student, query="Test") -> list:
    """Up to the request for the file."""
    await s.write(uz("button.check"))
    [found] = await s.write(query)
    [asked] = await s.press(next(iter(buttons(found).values())))
    return await s.press("worklang:uz-latn")


async def test_whole_way_from_start_to_feedback(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test davlat universiteti")
        s = student(dispatcher, w)
        [hello] = await s.write("/start")
        assert list(buttons(hello)) == ["O'zbekcha", "Русский"]
        [terms] = await s.press("lang:uz")
        assert "14 kun" in text_of(terms)
        _, menu = await s.press("consent:1")
        assert [b.text for row in menu.reply_markup.keyboard for b in row] == [
            uz(f"button.{name}") for name in ("check", "plan", "works", "help")
        ]

        [ask] = await s.write(uz("button.check"))
        assert list(buttons(ask)) == [uz("button.common_check"), uz("button.no_university")]
        [found] = await s.write("тест")
        data = buttons(found)["Test davlat universiteti"]
        [ask_lang] = await s.press(data)
        assert list(buttons(ask_lang)) == [uz("lang.uz-latn")]
        [ask_file] = await s.press("worklang:uz-latn")
        assert "Nizom" in text_of(ask_file) and "01.01.2025" in text_of(ask_file)

        [accepted] = await s.send_file("ish.DOCX")
        assert text_of(accepted) == uz("bot.status_loading")
        [check_id] = w.queue.ids
        notifier = ProgressNotifier(s.bot, w.services(ADMIN))
        await notifier.tick()
        # It is called accepted only after it has been saved.
        assert text_of(s.telegram.sent[-1]) == uz("bot.status_queued")
        before = len(s.telegram.sent)
        await notifier.tick()
        assert len(s.telegram.sent) == before  # Nothing has changed yet.

        await w.processor.process(check_id)
        await notifier.tick()
        await notifier.tick()
        result, report = s.telegram.sent[before:]
        assert isinstance(result, EditMessageText) and result.message_id == 1004  # "accepted"
        assert "Nizom" in result.text and uz("type.page") + ": 1" in result.text
        assert isinstance(report, SendDocument) and report.document.data == b"%PDF-report"
        assert text_of(report) == uz("bot.ask_useful")

        [second] = await s.press(buttons(report)["Ha"])
        assert "49 000" in text_of(second)
        [thanks] = await s.press(buttons(second)["Yo'q"])
        assert thanks.reply_markup is None
        async with w.sessions() as session:
            query = "SELECT useful, would_buy, price FROM feedback"
            assert (await session.execute(text(query))).one() == (True, False, 49000)

        # The university is offered next time without a search.
        [ask] = await s.write(uz("button.check"))
        assert "Test davlat universiteti" in buttons(ask)


async def test_nothing_works_without_consent(database, dispatcher):
    async with world(database) as w:
        s = student(dispatcher, w)
        for action in (
            s.write(uz("button.check")),
            s.send_file("a.docx"),
            s.press("uni:0"),
            s.press("request:start"),
        ):
            [answer] = await action
            assert "O'zbekcha" in buttons(answer)
        [refused] = await s.press("consent:0")
        assert text_of(refused) == uz("bot.consent_refused")
        assert w.storage.files == {}


async def test_nickname_activity_and_leaving_are_noted(database, dispatcher):
    async def row():
        async with w.sessions() as session:
            query = "SELECT username, seen_at, left_at FROM users WHERE telegram_id = 7"
            return (await session.execute(text(query))).one()

    async with world(database) as w:
        s = student(dispatcher, w, username="ali_m")
        await s.write("/start")
        username, seen_at, left_at = await row()
        # Nothing about the nickname is kept before the consent, which tells about it.
        assert username is None and seen_at is not None and left_at is None
        await s.press("lang:uz")
        await s.press("consent:1")
        assert (await row()).username == "ali_m"

        assert await s.stop_bot() == []
        left_at = (await row()).left_at
        assert left_at is not None
        await s.stop_bot()
        assert (await row()).left_at == left_at
        await s.stop_bot(stopped=False)
        assert (await row()).left_at is None
        await s.stop_bot()
        await s.write("/start")
        assert (await row()).left_at is None

        changed = student(dispatcher, w)
        await changed.write("/start")
        assert (await row()).username is None
        # A student who never wrote to the bot is not added.
        await student(dispatcher, w, user_id=8).stop_bot()
        async with w.sessions() as session:
            assert await session.scalar(text("SELECT count(*) FROM users")) == 1


async def test_student_writes_to_the_team_and_gets_an_answer(database, dispatcher):
    async with world(database) as w:
        s, boss = student(dispatcher, w, username="ali_m"), student(dispatcher, w, user_id=ADMIN)
        await agree(s)
        await agree(boss)

        async def start() -> None:
            [help_] = await s.write(uz("button.help"))
            [asked] = await s.press(buttons(help_)[uz("button.contact")])
            assert text_of(asked) == uz("bot.support_ask")

        async def ask(text: str) -> list:
            await start()
            return await s.write(text)

        to_admin, thanks = await ask("Narx {qancha}?")
        assert to_admin.chat_id == ADMIN and thanks.chat_id == 7
        assert text_of(thanks) == uz("bot.support_sent")
        assert text_of(to_admin) == uz(
            "admin.support_question", telegram_id=7, nick="@ali_m", text="Narx {qancha}?"
        )

        answer, done = await boss.reply("Bepul {0}", text_of(to_admin))
        assert answer.chat_id == 7 and text_of(answer) == uz("bot.support_answer", text="Bepul {0}")
        assert done.chat_id == ADMIN and text_of(done) == uz("admin.support_sent")
        # Only the administrator answers, and only to the number in the first line.
        [other] = await s.reply("salom", text_of(to_admin))
        assert text_of(other) == uz("bot.unknown")
        [ignored] = await boss.reply("salom", "Matn\n✉️ #u7 talabadan xabar")
        assert ignored.chat_id == ADMIN and text_of(ignored) == uz("bot.unknown")
        [failed] = await boss.reply("salom", "✉️ #u12345 talabadan xabar")
        assert text_of(failed) == uz("admin.support_failed")

        # A file is not a question, and a long text is asked to be shorter.
        await start()
        [again] = await s.send_file("a.docx")
        assert text_of(again) == uz("bot.support_ask")
        [shorter] = await s.write("a" * 2001)
        assert text_of(shorter) == uz("bot.support_too_long", limit=2000)
        for number in range(4):
            assert len(await ask(f"Savol {number}")) == 2
        [limit] = await ask("Yana")
        assert text_of(limit) == uz("bot.support_limit", limit=5)


async def test_contact_is_off_without_an_administrator(database, dispatcher):
    async with world(database) as w:
        s = Student(dispatcher, w.services(None))
        await agree(s)
        [help_] = await s.write(uz("button.help"))
        assert await s.press(buttons(help_)[uz("button.contact")]) == []
        assert s.alerts == [uz("bot.support_off")]


async def test_wrong_files_are_explained(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        s = student(dispatcher, w)
        await agree(s)
        [answer] = await s.send_file("early.docx")
        assert text_of(answer) == uz("bot.file_early") + "\n\n" + uz("bot.ask_university")
        assert uz("button.common_check") in buttons(answer)
        await choose(s)
        mb = 1024 * 1024
        for name, size, key in (
            ("ish.pdf", 10, "file_pdf"),
            ("ish.docx.zip", 10, "file_wrong_type"),
            ("ish", 10, "file_wrong_type"),
            ("ish.docx", 20 * mb + 1, "file_too_large"),
        ):
            [answer] = await s.send_file(name, size)
            assert text_of(answer) == uz(f"bot.{key}")
        [answer] = await s.write("mana faylim")
        assert text_of(answer) == uz("bot.file_wrong_type")
        assert w.queue.ids == []
        # The student is still at the same step.
        await s.send_file("ish.doc", 20 * mb)
        assert len(w.queue.ids) == 1


async def test_early_file_repeats_the_question_that_waits(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        await w.add_template("Test universiteti", faculty="Huquq")
        s = student(dispatcher, w)
        await agree(s)

        async def early(name: str = "ish.docx"):
            [answer] = await s.send_file(name)
            return answer

        assert text_of(await early("ish.pdf")) == uz("bot.file_pdf")
        await s.write(uz("button.check"))
        assert text_of(await early("ish.pdf")) == uz("bot.file_pdf")
        assert uz("bot.ask_university") in text_of(await early())
        [found] = await s.write("Test")
        await s.press(next(iter(buttons(found).values())))
        answer = await early()
        assert uz("bot.ask_faculty") in text_of(answer)
        await s.press(buttons(answer)[uz("button.other_faculty")])
        answer = await early()
        assert uz("bot.ask_work_language") in text_of(answer)
        assert w.queue.ids == []
        await s.press(buttons(answer)[uz("lang.uz-latn")])
        await early()
        assert len(w.queue.ids) == 1

        # Another file while the first one is being checked.
        assert text_of(await early()) == uz("bot.refused_active")


async def test_file_is_asked_about_when_it_is_not_a_dissertation(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        s = student(dispatcher, w)
        await agree(s)
        await choose(s)
        await s.send_file("ariza.docx")
        good, w.engine.result = w.engine.result, EngineResult(error="not_a_thesis")
        await w.processor.process(w.queue.ids[0])
        notifier = ProgressNotifier(s.bot, w.services(ADMIN))
        await notifier.tick()
        question = s.telegram.sent[-1]
        assert uz("error.not_a_thesis") in text_of(question)
        assert uz("bot.failed_not_a_thesis") in text_of(question)
        assert list(buttons(question)) == [uz("button.other_file"), uz("button.check_anyway")]

        await s.press(buttons(question)[uz("button.check_anyway")])
        w.engine.result = good
        await w.processor.process(w.queue.ids[1])
        await notifier.tick()
        assert isinstance(s.telegram.sent[-1], SendDocument)


async def test_student_says_that_the_result_is_wrong(database, dispatcher):
    async with world(database) as w:
        s = student(dispatcher, w)
        await agree(s)
        await w.new_order(telegram_id=7)
        await ProgressNotifier(s.bot, w.services(ADMIN)).tick()
        press = buttons(s.telegram.sent[-1])[uz("button.complain")]

        stranger = student(dispatcher, w, user_id=8)
        await agree(stranger)
        assert await stranger.press(press) == []

        [ask] = await s.press(press)
        assert text_of(ask) == uz("bot.ask_complaint")
        [again] = await s.send_file("rasm.docx")
        assert text_of(again) == uz("bot.ask_complaint")
        [thanks] = await s.write("15-bet: jadval raqami to'g'ri")
        assert text_of(thanks) == uz("bot.complaint_sent")
        [known] = await s.press(buttons(ask)[uz("button.no_comment")])
        assert text_of(known) == uz("bot.complaint_known")

        await NoticeNotifier(s.bot, w.notices, ADMIN).tick()
        notice = s.telegram.sent[-1]
        assert notice.chat_id == ADMIN and "№1" in notice.text
        assert "15-bet" not in notice.text  # It is only in the panel.


async def test_commands(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        s = student(dispatcher, w)
        await agree(s)
        [help_] = await s.write("/help")
        assert "20 MB" in text_of(help_)
        await choose(s)
        [cancelled] = await s.write("/cancel")
        assert text_of(cancelled) == uz("bot.cancelled")
        await s.send_file("ish.docx")
        assert w.queue.ids == []


async def test_university_without_template(database, dispatcher):
    async with world(database) as w:
        await w.add_template(None, approve=False, source_date=None)
        s = student(dispatcher, w)
        await agree(s)
        await s.press("request:start")
        await s.write("Yangi universitet")
        s.telegram.file = b"%PDF rules"
        offer, notice, copy = await s.send_file("talab.pdf")
        assert notice.chat_id == ADMIN and "Yangi universitet" in notice.text
        assert isinstance(copy, CopyMessage) and copy.chat_id == ADMIN
        assert list(w.storage.files.values()) == [b"%PDF rules"]
        assert "umumiy talab" in text_of(offer)

        [ask_lang] = await s.press(buttons(offer)[uz("button.common_check")])
        [ask_file] = await s.press("worklang:uz-latn")
        assert uz("bot.source_common") in text_of(ask_file)
        await s.send_file("ish.docx")
        await w.processor.process(w.queue.ids[0])
        view = await w.checks.view(w.queue.ids[0])
        assert view.source.common
        assert uz("bot.source_common") in summary(view)


async def test_common_requirements_need_no_request(database, dispatcher):
    async with world(database) as w:
        await w.add_template(None)
        s = student(dispatcher, w)
        await agree(s)
        # One requirement for all, also when a university has the same one under its own name.
        await w.add_template("Test universiteti")
        for action in (s.write(uz("button.check")), s.write("Test"), s.send_file("ish.docx")):
            [ask_lang] = await action
            assert uz("bot.ask_work_language") in text_of(ask_lang)
        [ask_file] = await s.press(buttons(ask_lang)[uz("lang.uz-latn")])
        assert "Nizom" in text_of(ask_file)  # The source of the requirement is named.
        assert uz("bot.common_instead") not in text_of(ask_file)

        # The question comes back with the first university that asks for something else.
        await w.add_template("Boshqa universitet", config={"body": {"size_pt": 13}})
        [answer] = await s.write(uz("button.check"))
        assert text_of(answer) == uz("bot.ask_university")
        [answer] = await s.write("Yangi universitet")
        assert text_of(answer) == uz("bot.university_not_found")
        assert uz("button.no_university") in buttons(answer)


async def test_requests_are_limited_and_work_without_a_document(database, dispatcher):
    async with world(database) as w:
        s = student(dispatcher, w)
        await agree(s)
        for _ in range(3):
            await s.press("request:start")
            [ask] = await s.write("Yangi universitet")
            offer, notice = await s.press(buttons(ask)[uz("button.no_file")])
            assert notice.chat_id == ADMIN
        [answer] = await s.press("request:start")
        assert text_of(answer) == uz("bot.request_limit")


async def test_draft_and_missing_language_are_shown_honestly(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti", approve=False, source_date=None)
        await w.add_template(None, approve=False, lang="ru", source_date=None)
        s = student(dispatcher, w)
        await agree(s)
        [ask_file] = await choose(s)
        assert uz("report.note_draft") in text_of(ask_file)
        [ask_file] = await s.press("worklang:ru")
        assert uz("bot.common_instead") in text_of(ask_file)


async def test_faculty_is_asked_when_it_matters(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        special = await w.add_template("Test universiteti", faculty="Huquq")
        s = student(dispatcher, w)
        await agree(s)
        await s.write(uz("button.check"))
        [found] = await s.write("Test")
        [ask] = await s.press(next(iter(buttons(found).values())))
        assert list(buttons(ask)) == ["Huquq", uz("button.other_faculty")]
        await s.press("faculty:0")
        await s.press("worklang:uz-latn")
        await s.send_file("ish.docx")
        async with w.sessions() as session:
            assert await session.scalar(text("SELECT template_id FROM documents")) == special
        [answer] = await s.press("faculty:5")
        assert text_of(answer) == uz("bot.start_again")


async def test_failed_check_can_be_repeated(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        s = student(dispatcher, w)
        await agree(s)
        await choose(s)
        await s.send_file("ish.docx")
        good, w.engine.result = w.engine.result, EngineResult(error="render_failed")
        await w.processor.process(w.queue.ids[0])
        notifier = ProgressNotifier(s.bot, w.services(ADMIN))
        await notifier.tick()
        failed = s.telegram.sent[-1]
        assert uz("error.render_failed") in text_of(failed)
        [queued] = await s.press(buttons(failed)[uz("button.retry")], failed.message_id)
        assert text_of(queued) == uz("bot.status_queued")
        w.engine.result = good
        await w.processor.process(w.queue.ids[1])
        await notifier.tick()
        assert isinstance(s.telegram.sent[-1], SendDocument)

        w.engine.result = EngineResult(error="encrypted")
        await choose(s)
        await s.send_file("ish.docx")
        await w.processor.process(w.queue.ids[2])
        await notifier.tick()
        assert list(buttons(s.telegram.sent[-1])) == [uz("button.other_file")]


async def test_limit_is_explained(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        s = student(dispatcher, w)
        await agree(s)
        for _ in range(2):
            await choose(s)
            await s.send_file("ish.docx")
            [active] = await s.write(uz("button.check"))
            assert text_of(active) == uz("bot.refused_active")
            await w.processor.process(w.queue.ids[-1])
        [answer] = await s.write(uz("button.check"))
        assert text_of(answer) == uz("bot.refused_limit")


async def test_works_are_listed_and_deleted(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        s = student(dispatcher, w)
        await agree(s)
        [empty] = await s.write(uz("button.works"))
        assert text_of(empty) == uz("bot.no_works")
        await choose(s)
        await s.send_file("Karimov dissertatsiya.docx")
        check_id = w.queue.ids[0]
        await w.processor.process(check_id)
        [works] = await s.write(uz("button.works"))
        assert "Test universiteti" in text_of(works) and "Karimov" not in text_of(works)
        [report] = await s.press(buttons(works)[uz("button.report", number=1)])
        assert report.document.data == b"%PDF-report"

        stranger = student(dispatcher, w, user_id=8)
        await agree(stranger)
        for action in ("report", "ask"):
            assert await stranger.press(f"work:{action}:{check_id}") == []
        await stranger.press(f"work:delete:{check_id}")
        assert len(w.storage.files) == 2

        [question] = await s.press(buttons(works)[uz("button.delete", number=1)])
        [kept] = await s.press(buttons(question)[uz("button.keep")])
        assert len(w.storage.files) == 2
        [deleted] = await s.press(buttons(question)[uz("button.delete_now")])
        assert text_of(deleted) == uz("bot.deleted")
        assert w.storage.files == {}
        assert await s.press(f"answer:useful:{check_id}:1") == []
        assert s.alerts[-1] == uz("bot.work_gone")


async def test_deleting_a_waiting_work_updates_its_message(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        s = student(dispatcher, w)
        await agree(s)
        await choose(s)
        await s.send_file("ish.docx")
        _, progress = await s.press(f"work:delete:{w.queue.ids[0]}")
        assert text_of(progress) == uz("bot.status_deleted")


async def test_state_survives_a_restart(database, dispatcher):
    settings = load_settings()

    def storage():
        password = settings.redis_password.get_secret_value()
        redis = Redis(host=settings.redis_host, port=settings.redis_port, password=password, db=14)
        return RedisStorage(redis)

    async with world(database) as w:
        await w.add_template("Test universiteti")
        dispatcher.fsm.storage = first = storage()
        s = student(dispatcher, w)
        try:
            await agree(s)
            await choose(s)
            dispatcher.fsm.storage = second = storage()
            await s.send_file("ish.docx")
            assert len(w.queue.ids) == 1
        finally:
            await first.redis.flushdb()
            await first.close()
            await second.close()


async def test_progress_survives_telegram_errors(database, dispatcher, caplog):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        s = student(dispatcher, w)
        await agree(s)
        await choose(s)
        await s.send_file("ish.docx")
        await w.processor.process(w.queue.ids[0])
        notifier = ProgressNotifier(s.bot, w.services(ADMIN))
        method = SendMessage(chat_id=7, text="x")

        s.telegram.fail_on = {EditMessageText: TelegramNetworkError(method, "42:TEST")}
        await notifier.tick()
        assert await w.checks.not_shown()  # Tried again later.
        assert "42:TEST" not in caplog.text

        # The progress message is gone: a new one is sent.
        s.telegram.fail_on = {EditMessageText: TelegramBadRequest(method, "message not found")}
        await notifier.tick()
        assert [type(m) for m in s.telegram.sent[-2:]] == [SendMessage, SendDocument]
        assert not await w.checks.not_shown()


async def test_blocked_bot_does_not_stop_the_others(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        s = student(dispatcher, w)
        await agree(s)
        await choose(s)
        await s.send_file("ish.docx")
        await w.processor.process(w.queue.ids[0])
        method = SendMessage(chat_id=7, text="x")
        s.telegram.fail_on = {SendDocument: TelegramForbiddenError(method, "blocked")}
        await ProgressNotifier(s.bot, w.services(ADMIN)).tick()
        assert not await w.checks.not_shown()


async def test_errors_are_hidden_from_logs_and_explained(database, dispatcher, caplog):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        s = student(dispatcher, w)
        await agree(s)
        await choose(s)

        async def broken(*args):
            raise RuntimeError("https://api.telegram.org/file/bot42:TEST/x")

        w.checks.submit = broken
        *_, answer = await s.send_file("ish.docx")
        assert text_of(answer) == uz("bot.upload_failed")
        w.catalog.search = broken
        await s.write(uz("button.check"))
        [answer] = await s.write("Test")
        assert text_of(answer) == uz("bot.error")
        assert "RuntimeError" in caplog.text and "42:TEST" not in caplog.text


async def test_russian_dialogue(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti")
        s = student(dispatcher, w, lang="ru")
        await s.write("/start")
        await s.press("lang:ru")
        await s.press("consent:1")
        await s.write(translate("button.check", "ru"))
        await s.press("uni:1")
        await s.press("worklang:uz-latn")
        await s.send_file("ish.docx")
        await w.processor.process(w.queue.ids[0])
        assert w.engine.jobs[0].lang == "ru"
        assert summary(await w.checks.view(w.queue.ids[0])).startswith("✅ Проверка готова")


async def test_long_summary_fits_into_a_message(database, dispatcher):
    async with world(database) as w:
        await w.add_template("U" * 290, source_name="N" * 490)
        user = await w.users.get(7, "uz")
        missing = [
            issue(
                n,
                type="section",
                message_key="section.missing",
                params={"section": "S" * 400},
                severity=Severity.ERROR,
            )
            for n in range(9)
        ]
        w.engine.result = EngineResult(issues=missing + [issue(n) for n in range(1, 13)])
        check_id = await w.checks.submit(user.id, 1, 5, b"x")
        await w.processor.process(check_id)
        message = summary(await w.checks.view(check_id))
        assert len(message) <= MAX_LENGTH
        assert uz("bot.full_report") in message

        w.engine.result = EngineResult(issues=[issue(n) for n in range(1, 13)])
        check_id = await w.checks.submit(user.id, 1, 5, b"x")
        await w.processor.process(check_id)
        message = summary(await w.checks.view(check_id))
        assert "\n10. " in message and "\n11. " not in message


async def test_buying_a_fixed_file(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test davlat universiteti")
        options = {"providers": {"click": w.click, "payme": w.payme}, "payment_test_mode": False}
        services = w.services(ADMIN, bot_link="https://t.me/test_bot", **options)
        s = Student(dispatcher, services)
        await agree(s)
        await choose(s)
        await s.send_file("ish.docx")
        await w.processor.process(w.queue.ids[0])
        await ProgressNotifier(s.bot, services).tick()
        report = s.telegram.sent[-1]
        assert report.document.filename == "ish - hisobot.pdf"
        buy = uz("button.buy", price="49 000")
        assert list(buttons(report)) == ["Ha", "Yo'q", buy, uz("button.complain")]
        [thanks] = await s.press(buttons(report)["Ha"])
        assert text_of(thanks) == uz("bot.thanks")

        [order] = await s.press(next(iter(buttons(thanks).values())))
        assert "№1" in text_of(order) and "49 000" in text_of(order)
        links = list(buttons(order).values())
        assert links[0].startswith("https://my.click.uz/") and "test.paycom.uz" in links[1]

        await w.pay(1)
        notifier = FixNotifier(s.bot, services)
        before = len(s.telegram.sent)
        await notifier.tick()
        # A paid work cannot be deleted while it is being fixed.
        await s.press("work:delete:1")
        assert s.alerts[-1] == uz("bot.refused_fixing")
        await w.fixer.process(w.queue.fixes[0])
        await notifier.tick()
        await notifier.tick()
        paid, done, files = s.telegram.sent[before:][0], *s.telegram.sent[-2:]
        assert isinstance(paid, SendMessage) and "№1" in paid.text
        assert isinstance(done, EditMessageText) and ": 5 ta" in done.text
        assert isinstance(files, SendMediaGroup)
        assert [m.media.data for m in files.media] == [b"PK fixed", b"PK changes"]
        assert [m.media.filename for m in files.media] == ["ish.docx", "ish - ozgarishlar.docx"]

        # A new version.
        [ask] = await s.press(next(iter(buttons(done).values())))
        assert "3 ta" in text_of(ask)
        [wrong] = await s.send_file("ish.pdf")
        assert text_of(wrong) == uz("bot.file_pdf")
        [accepted] = await s.send_file("ish2.docx")
        assert text_of(accepted) == uz("bot.status_loading")
        await w.fixer.process(w.queue.fixes[1])
        await notifier.tick()
        assert isinstance(s.telegram.sent[-1], SendMediaGroup)
        # The new version has its own name.
        assert s.telegram.sent[-1].media[0].media.filename == "ish2.docx"

        works, orders = await s.write(uz("button.works"))
        assert uz("button.fix_work", number=1) not in buttons(works)
        assert "2 marta" in text_of(orders)
        found = buttons(orders)
        [again] = await s.press(found[uz("button.fixed_file", number=1)])
        assert isinstance(again, SendMediaGroup)
        [sure] = await s.press(found[uz("button.delete_files", number=1)])
        [deleted] = await s.press(buttons(sure)[uz("button.delete_now")])
        assert text_of(deleted) == uz("bot.deleted")
        assert w.storage.files == {}


async def test_free_file_from_the_report_to_the_list_of_works(database, dispatcher):
    async with world(database) as w:
        w.offer_free()
        await w.add_template("Test universiteti")
        # Payments are not connected, and the free file does not need them.
        s = student(dispatcher, w)
        services = w.services(ADMIN)
        await agree(s)
        await choose(s)
        await s.send_file("ish.docx")
        await w.processor.process(w.queue.ids[0])
        await ProgressNotifier(s.bot, services).tick()
        report = s.telegram.sent[-1]
        free = uz("button.free_fix")
        assert list(buttons(report)) == ["Ha", "Yo'q", free, uz("button.complain")]
        [thanks] = await s.press(buttons(report)["Ha"])
        assert list(buttons(thanks)) == [free, uz("button.complain")]

        [ask] = await s.press(buttons(thanks)[free])
        assert "bir marta" in text_of(ask) and ": 1 ta" in text_of(ask)
        [later] = await s.press(buttons(ask)[uz("button.free_later")])
        assert text_of(later) == uz("bot.free_later") and w.queue.fixes == []
        [works] = await s.write(uz("button.works"))
        [ask] = await s.press(buttons(works)[uz("button.free_work", number=1)])
        take = buttons(ask)[uz("button.free_take")]
        [queued] = await s.press(take)
        assert text_of(queued) == uz("bot.free_queued")
        assert await s.press(take) == []
        assert s.alerts == [uz("bot.order_free_used")]

        await w.fixer.process(*w.queue.fixes)
        await FixNotifier(s.bot, services).tick()
        done, files = s.telegram.sent[-2:]
        # The message that was confirmed is changed, and no new versions are offered.
        assert isinstance(done, EditMessageText) and done.message_id == 500
        assert "to'lov" not in done.text.casefold() and done.reply_markup is None
        assert isinstance(files, SendMediaGroup)

        works, orders = await s.write(uz("button.works"))
        assert uz("button.free_work", number=1) not in buttons(works)
        assert uz("bot.free_ready") in text_of(orders)
        [again] = await s.press(buttons(orders)[uz("button.fixed_file", number=1)])
        assert isinstance(again, SendMediaGroup)


async def test_failed_free_file_is_explained(database, dispatcher):
    async with world(database) as w:
        w.offer_free()
        view, user_id = await w.checked(7)
        s = student(dispatcher, w)
        await agree(s)
        await s.press(f"free:take:{view.id}")
        w.fix_engine.result = EngineResult(error="integrity")
        await w.fixer.process(*w.queue.fixes)
        await FixNotifier(s.bot, w.services(ADMIN)).tick()
        failed = s.telegram.sent[-1]
        assert uz("bot.free_failed") in text_of(failed)
        assert "administrator" not in text_of(failed)  # There is no money to return.


async def test_only_the_administrator_buys_in_test_mode(database, dispatcher):
    async with world(database) as w:
        await w.new_order(7)
        services = w.services(ADMIN, providers={"click": w.click})
        s = Student(dispatcher, services)
        await agree(s)
        assert await s.press("buy:1") == []
        assert s.alerts == [uz("bot.order_nothing")]
        # Buttons of the administrator do nothing for others.
        assert await s.press("admin:refund_sure:1") == []
        assert s.alerts[-1] == uz("bot.start_again")

        await w.new_order(ADMIN)
        admin = Student(dispatcher, services, user_id=ADMIN)
        await agree(admin)
        [order] = await admin.press("buy:2")
        assert "№2" in text_of(order)


async def test_refund_is_confirmed_by_the_administrator(database, dispatcher):
    async with world(database) as w:
        order_id = await w.new_order(7)
        services = w.services(ADMIN)
        await w.pay(order_id)
        w.fix_engine.result = EngineResult(error="integrity")
        await w.fixer.process(w.queue.fixes[0])
        admin = Student(dispatcher, services, user_id=ADMIN)
        await agree(admin)
        await FixNotifier(admin.bot, services).tick()
        assert uz("bot.fix_failed_refund", number=order_id) in admin.telegram.sent[-1].text

        # Nothing is lost while the administrator is unknown or unreachable.
        await NoticeNotifier(admin.bot, w.notices, None).tick()
        notifier = NoticeNotifier(admin.bot, w.notices, ADMIN)
        sent = admin.telegram.sent
        admin.telegram.fail_on[SendMessage] = TelegramForbiddenError(sent[-1], "blocked")
        await notifier.tick()
        admin.telegram.fail_on.clear()
        assert len(await w.notices.unsent(with_admin=True)) == 1
        await NoticeNotifier(admin.bot, w.notices, ADMIN).tick()
        notice = admin.telegram.sent[-1]
        assert notice.chat_id == ADMIN and "49 000" in notice.text

        [sure] = await admin.press(next(iter(buttons(notice).values())), text=notice.text)
        assert (await w.payments.find("test", "t1")).status == "refund_pending"
        data = buttons(sure)[uz("button.admin_refund_sure")]
        [done] = await admin.press(data, text=notice.text)
        assert uz("admin.refund_sure") in done.text
        assert (await w.payments.find("test", "t1")).status == "refunded"
        [again] = await admin.press(data, text=notice.text)
        assert uz("admin.already") in again.text
        # The student is told only after the time to undo the mark.
        await notifier.tick()
        assert admin.telegram.sent[-1].chat_id == ADMIN
        async with w.sessions.begin() as session:
            await session.execute(text("UPDATE notices SET send_after = now() - interval '1 s'"))
        await notifier.tick()
        assert admin.telegram.sent[-1].chat_id == 7
        assert "49 000" in admin.telegram.sent[-1].text


# The plan assistant


def planner(dispatcher, w, provider=None, catalogues=None, **options) -> Student:
    plans = plan_service(w.sessions, provider, catalogues, **options)
    return Student(dispatcher, w.services(ADMIN, plans=plans))


def button(methods, key: str, **params) -> str:
    """Data of the button with this text in any of the messages."""
    found = [buttons(m) for m in methods if getattr(m, "reply_markup", None)]
    return next(b[uz(key, **params)] for b in found if uz(key, **params) in b)


async def to_questions(s: Student) -> list:
    await agree(s)
    await s.write(uz("button.plan"))
    await s.write(TOPIC)
    await s.write("Iqtisodiyot")
    return await s.press("planlang:uz-latn")


async def to_variants(s: Student) -> list:
    sent = await to_questions(s)
    for number in range(5):
        sent = await s.write(f"Javob {number}")
    return sent


async def to_review(s: Student) -> list:
    sent = await to_variants(s)
    sent = await s.press(button(sent, "button.plan_choose", number=1))
    await s.press(button(sent, "button.plan_accept"))
    await s.write("Turizm xizmatlarini raqamlashtirish yo'llarini taklif qilish")
    return await s.write("Nazariyani o'rganish\nHolatni tahlil qilish")


async def test_student_decides_who_opens_the_work(database, dispatcher):
    async with world(database) as w:
        s = student(dispatcher, w)
        await agree(s)
        await w.new_order(telegram_id=7)
        await w.access.ask(1, "error", "panel:boss")
        notifier = NoticeNotifier(s.bot, w.notices, None)
        await notifier.tick()
        question = s.telegram.sent[-1]
        assert question.chat_id == 7 and uz("access_reason.error") in question.text
        allow, deny = buttons(question).values()

        stranger = student(dispatcher, w, user_id=8)
        await agree(stranger)
        [gone] = await stranger.press(allow)
        assert text_of(gone) == uz("bot.access_gone")

        [allowed] = await s.press(allow)
        assert text_of(allowed) == uz("bot.access_allowed", days=3)
        assert (await w.access.open(1, "source", None, "panel:boss"))[1] == b"file"
        [revoke] = buttons(allowed).values()
        [denied] = await s.press(revoke)
        assert text_of(denied) == uz("bot.access_denied")
        # An old button does not give the permission again.
        [still] = await s.press(allow)
        assert text_of(still) == uz("bot.access_denied")


async def test_student_is_told_about_the_request(database, dispatcher):
    async with world(database) as w:
        s = student(dispatcher, w)
        await agree(s)
        user = await w.users.get(7, "uz")
        for name in ("Birinchi", "Ikkinchi"):
            await w.users.request_template(user.id, name, None)
        async with w.sessions.begin() as session:
            session.add(Notice(kind=NoticeKind.REQUEST_DONE, request_id=1))
            session.add(Notice(kind=NoticeKind.REQUEST_REJECTED, request_id=2))
        notifier = NoticeNotifier(s.bot, w.notices, None)
        await notifier.tick()
        done, rejected = s.telegram.sent[-2:]
        assert text_of(done) == uz("notice.request_done", university="Birinchi")
        assert text_of(rejected) == uz("notice.request_rejected", university="Ikkinchi")
        [asked] = await s.press(*buttons(done).values())
        assert text_of(asked)
        assert await w.notices.unsent(with_admin=True) == []


async def test_plan_without_a_key_is_not_offered(database, dispatcher):
    async with world(database) as w:
        s = student(dispatcher, w)
        await agree(s)
        [answer] = await s.write(uz("button.plan"))
        assert text_of(answer) == uz("bot.plan_not_ready")
        await s.press("plan:open:1:1:0")
        await s.press("para:1:1:1")
        assert s.alerts == [uz("bot.plan_gone")] * 2


async def test_whole_plan(database, dispatcher):
    async with world(database) as w:
        s = planner(dispatcher, w)
        await agree(s)
        [hello] = await s.write(uz("button.plan"))
        assert "sun'iy intellekt" in text_of(hello)
        [short] = await s.write("Turizm")
        assert text_of(short) == uz("bot.plan_topic_length")
        [file] = await s.send_file("ish.docx")
        assert text_of(file) == uz("bot.plan_no_files")
        await s.write(TOPIC)
        [ask] = await s.write("Iqtisodiyot")
        assert len(buttons(ask)) == 4

        wait, gone, intro, first = await s.press("planlang:uz-latn")
        assert text_of(wait) == uz("bot.plan_wait") and isinstance(gone, DeleteMessage)
        assert "5 ta savol" in text_of(intro) and text_of(first).startswith("1/5. ")
        skip = button([first], "button.plan_skip")
        [second] = await s.press(skip)
        assert text_of(second).startswith("2/5. ")
        # The same button once more must not skip the next question.
        [old] = await s.press(skip)
        assert text_of(old) == uz("bot.plan_old_button")
        [too_long] = await s.write("a" * 601)
        assert "600" in text_of(too_long)
        for number in range(3):
            await s.write(f"Javob {number}")
        sent = await s.write("Oxirgi javob")
        variants = sent[2:5]
        assert [text_of(m).splitlines()[0] for m in variants] == [f"{n}-variant" for n in (1, 2, 3)]

        outline, choice = await s.press(button(sent, "button.plan_choose", number=2))
        assert text_of(choice) == uz("bot.plan_outline")
        [broken] = await s.write("Rejam yaxshi")
        assert text_of(broken) == uz("bot.plan_outline_shape")
        edited = text_of(outline).replace("Xorijiy tajriba", "Mahalliy tajriba")
        outline, choice = await s.write(edited)
        assert "1.2. Mahalliy tajriba" in text_of(outline)

        [goal] = await s.press(button([choice], "button.plan_accept"))
        assert text_of(goal) == uz("bot.plan_ask_goal")
        [tasks] = await s.write("Turizm xizmatlarini raqamlashtirish yo'llarini taklif qilish")
        assert text_of(tasks) == uz("bot.plan_ask_tasks")
        [one] = await s.write("Bitta vazifa")
        assert text_of(one) == uz("bot.plan_tasks_count")
        *_, review = await s.write("Nazariyani o'rganish\nHolatni tahlil qilish")
        assert "✅ 2-vazifa (paragraf: 1.1)" in text_of(review)

        *_, ready, document = await s.press(button([review], "button.plan_finish"))
        assert uz("bot.plan_ready") in text_of(ready)
        assert isinstance(document, SendDocument) and document.document.data[:2] == b"PK"
        assert text_of(document).startswith(uz("bot.plan_file_common"))
        [paragraph] = await s.press(buttons(ready)["1.2"])
        assert text_of(paragraph).startswith("1.2. Mahalliy tajriba")
        assert "https://doi.org/10.1/digital" in text_of(paragraph)

        [listed] = await s.write(uz("button.plan"))
        assert uz("bot.plan_ready_state") in text_of(listed)
        [sure] = await s.press(button([listed], "button.plan_delete", number=1))
        await s.press(button([sure], "button.delete_now"))
        [hello] = await s.write(uz("button.plan"))
        assert uz("bot.plan_ask_topic") in text_of(hello)


async def test_plan_file_follows_the_chosen_university(database, dispatcher):
    async with world(database) as w:
        await w.add_template("Test universiteti", approve=False)
        s = planner(dispatcher, w)
        await agree(s)
        await choose(s)
        *_, document = await s.press(button(await to_review(s), "button.plan_finish"))
        assert "Test universiteti" in text_of(document)
        assert uz("report.note_draft") in text_of(document)


async def test_unfinished_plan_is_continued(database, dispatcher):
    async with world(database) as w:
        s = planner(dispatcher, w)
        await to_questions(s)
        await s.write("Birinchi javob")
        # The menu works in the middle of the plan.
        [help_] = await s.write(uz("button.help"))
        assert "Ilmdosh" in text_of(help_)
        [check] = await s.write(uz("button.check"))
        assert text_of(check) == uz("bot.ask_university")
        [listed] = await s.write(uz("button.plan"))
        assert uz("bot.plan_unfinished_state") in text_of(listed)
        [question] = await s.press(button([listed], "button.plan_open", number=1))
        assert text_of(question).startswith("2/5. ")


async def test_answers_of_the_plan_are_corrected(database, dispatcher):
    async with world(database) as w:
        s = planner(dispatcher, w)
        await to_questions(s)
        [second] = await s.write("Birinchi javob")
        [listed] = await s.press(button([second], "button.plan_answers"))
        assert "Birinchi javob" in text_of(listed) and "2. " not in text_of(listed)
        [ask] = await s.press(buttons(listed)["1"])
        assert "Birinchi javob" in text_of(ask)
        [long] = await s.write("a" * 601)
        assert "600" in text_of(long)
        [listed] = await s.write("Tuzatilgan javob")
        assert "Tuzatilgan" in text_of(listed) and "Birinchi" not in text_of(listed)
        # The next text answers the next question.
        [third] = await s.write("Ikkinchi javob")
        assert text_of(third).startswith("3/5. ")
        for number in range(2):
            await s.write(f"Javob {number}")
        sent = await s.write("Oxirgi javob")

        [listed] = await s.press(button(sent, "button.plan_answers"))
        [ask] = await s.press(buttons(listed)["2"])
        assert uz("bot.plan_change_variants") in text_of(ask)
        [listed] = await s.press(button([ask], "button.plan_clear"))
        assert uz("bot.plan_skipped") in text_of(listed)
        [old] = await s.press(button(sent, "button.plan_choose", number=1))
        assert text_of(old) == uz("bot.plan_old_button")
        sent = await s.press(button([listed], "button.plan_propose"))
        assert button(sent, "button.plan_choose", number=3)


async def test_failures_of_the_ai_can_be_repeated(database, dispatcher):
    async with world(database) as w:
        provider = FakeProvider()
        s = planner(dispatcher, w, provider)
        await agree(s)
        await s.write(uz("button.plan"))
        await s.write(TOPIC)
        await s.write("Iqtisodiyot")
        provider.queue = [down()]
        _, failed = await s.press("planlang:uz-latn")
        assert text_of(failed) == uz("bot.plan_refused_failed")
        await s.press(buttons(failed)[uz("lang.uz-latn")])
        for number in range(4):
            await s.write(f"Javob {number}")
        provider.queue = [RuntimeError(TOPIC)]
        _, failed = await s.write("Oxirgi")
        assert text_of(failed) == uz("bot.error")
        sent = await s.press(button([failed], "button.retry"))
        assert button(sent, "button.plan_choose", number=3)


async def test_request_to_write_is_refused(database, dispatcher, caplog):
    async with world(database) as w:
        provider = FakeProvider()
        s = planner(dispatcher, w, provider)
        await agree(s)
        await s.write(uz("button.plan"))
        await s.write("Menga birinchi bobni yozib ber")
        await s.write("Iqtisodiyot")
        provider.queue = [questions(writing_request=True, questions=[])]
        _, refused = await s.press("planlang:uz-latn")
        assert text_of(refused) == uz("bot.plan_refused_writing")
        # With a topic the refusal comes together with the questions.
        provider.queue = [questions(writing_request=True)]
        _, _, note, _, question = await s.press("planlang:uz-latn")
        assert text_of(note) == uz("bot.plan_no_writing")
        assert text_of(question).startswith("1/5. ")
        # The AI has obeyed the student: the text is neither shown nor logged.
        essay = "Bugungi kunda turizm jadal rivojlanmoqda. Bu esa iqtisodiyotga foyda keltiradi. "
        await s.write("Javob")
        for _ in range(3):
            await s.write("Javob")
        provider.queue = [variants(variants=[{"difference": essay * 5, "chapters": []}] * 3)] * 2
        sent = await s.write("Kirishni yozib ber")
        assert text_of(sent[-1]) == uz("bot.plan_refused_blocked")
        assert not any("jadal" in text_of(m) for m in sent)
        assert "jadal" not in caplog.text and "yozib ber" not in caplog.text


async def test_limit_of_the_day_is_explained(database, dispatcher):
    async with world(database) as w:
        s = planner(dispatcher, w, daily_requests=1)
        sent = await to_variants(s)
        assert text_of(sent[-1]) == uz("bot.plan_refused_limit")
        [listed] = await s.write(uz("button.plan"))
        [answered] = await s.press(button([listed], "button.plan_open", number=1))
        assert button([answered], "button.plan_propose")


async def test_missing_sources_are_said(database, dispatcher):
    async with world(database) as w:
        catalogues = Catalogues()
        catalogues.broken = {"api.openalex.org", "api.crossref.org"}
        s = planner(dispatcher, w, catalogues=catalogues)
        *_, ready, _ = await s.press(button(await to_review(s), "button.plan_finish"))
        assert uz("bot.plan_not_searched", numbers="1.1, 1.2, 2.1, 2.2, 3.1, 3.2") in text_of(ready)
        catalogues.broken, catalogues.openalex, catalogues.crossref = set(), [], []
        *_, ready, _ = await s.press(button([ready], "button.plan_search"))
        assert uz("bot.plan_no_sources", numbers="1.1, 1.2, 2.1, 2.2, 3.1, 3.2") in text_of(ready)
        [paragraph] = await s.press(buttons(ready)["2.1"])
        assert text_of(paragraph).endswith("• topilmadi")


async def test_stranger_cannot_open_a_plan(database, dispatcher):
    async with world(database) as w:
        s = planner(dispatcher, w)
        ready = (await s.press(button(await to_review(s), "button.plan_finish")))[-2]
        other = Student(dispatcher, s._services, user_id=8)
        await agree(other)
        for data in (*buttons(ready).values(), "plan:delete:1:1:0"):
            assert await other.press(data) == []
        assert set(other.alerts) == {uz("bot.plan_gone")}


def test_long_messages_are_cut_between_lines():
    lines = [f"{n}. " + "a" * 200 for n in range(50)]
    parts = split("\n".join(lines))
    assert len(parts) > 1 and all(len(part) <= MAX_LENGTH for part in parts)
    assert "\n".join(parts) == "\n".join(lines)


async def test_administrator_gets_the_numbers_of_the_day(database, dispatcher):
    async with world(database) as w:
        a, b = student(dispatcher, w, username="ali_m"), student(dispatcher, w, user_id=8)
        for s in (a, b):
            await agree(s)
        await b.stop_bot()
        [help_] = await a.write(uz("button.help"))
        await a.press(buttons(help_)[uz("button.contact")])
        await a.write("Savol")
        await w.pay(await w.new_order(1))
        async with w.sessions() as session:
            await session.execute(
                text(
                    "INSERT INTO plans (user_id, topic, direction, lang, step) "
                    "VALUES (1, 't', 'd', 'uz', 'answers')"
                )
            )
            await session.commit()

        now = [datetime.combine(today(), time(REPORT_HOUR - 1, 59), TASHKENT)]
        service = DailyReportService(w.sessions, LimitRepository(w.redis), lambda: now[0])
        telegram = FakeTelegram()
        reporter = DailyReporter(Bot("42:TEST", session=telegram), service, ADMIN)
        await reporter.tick()
        assert telegram.sent == []

        now[0] += timedelta(minutes=1)
        method = SendMessage(chat_id=ADMIN, text="x")
        telegram.fail_on = {SendMessage: TelegramNetworkError(method, "down")}
        with pytest.raises(TelegramNetworkError):
            await reporter.tick()
        # What was not sent is tried again.
        telegram.fail_on = {}
        await reporter.tick()
        await reporter.tick()
        [report] = telegram.sent
        expected = DayNumbers(
            day=today(),
            joined=3,
            active=3,
            left=1,
            checks=1,
            plans=1,
            questions=1,
            orders=1,
            revenue=w.tariffs.fix.price,
        )
        assert report.chat_id == ADMIN and report.text == report_text(expected)
        assert "📄 Tekshiruvlar: 1" in report.text and "✉️ Jamoaga savollar: 1" in report.text

        # The next day has its own report, and the numbers of the past day are not in it.
        now[0] += timedelta(days=1)
        await reporter.tick()
        assert telegram.sent[-1].text == report_text(DayNumbers(day=today() + timedelta(days=1)))
