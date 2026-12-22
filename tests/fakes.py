"""Replacements of Telegram, the storage, the queue and the engine."""

import io
import itertools
import os
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import (
    AnswerCallbackQuery,
    EditMessageCaption,
    EditMessageText,
    GetFile,
    SendDocument,
    SendMediaGroup,
    SendMessage,
)
from aiogram.types import (
    CallbackQuery,
    Chat,
    ChatMemberBanned,
    ChatMemberMember,
    ChatMemberUpdated,
    Document,
    File,
    Message,
    Update,
    User,
)
from redis.asyncio import Redis

from app.bot.context import Services
from app.config import load_settings
from app.crypto import panel_cipher
from app.db import create_engine, create_sessions
from app.repositories.limits import LimitRepository
from app.repositories.templates import TemplateRepository
from app.services.access import AccessService
from app.services.catalog import CatalogService
from app.services.checks import CheckService
from app.services.fixes import FixService
from app.services.fixing import FixProcessor
from app.services.limits import DailyLimit, MessageLimit
from app.services.notices import NoticeService
from app.services.orders import OrderService
from app.services.payments import PaymentService
from app.services.payments.click import ClickProvider
from app.services.payments.payme import PaymeProvider
from app.services.processing import CheckProcessor, EngineResult
from app.services.templates import TemplateInput, TemplateService
from app.services.users import UserService
from app.tariffs import FreeFix, load_tariffs
from docengine.issues import Issue, Location, Severity

NOW = datetime(2026, 1, 1, tzinfo=UTC)
SECRET_WORDS = "Maxfiy dissertatsiya matni"
# Tests that run at the same time need different ones.
TEST_REDIS_DB = int(os.environ.get("TEST_REDIS_DB", "15"))
FIXED = EngineResult(
    fixed=b"PK fixed",
    changes=b"PK changes",
    fixed_count=5,
    remaining_count=2,
    fingerprint=[1, 2, 3],
)


class FakeStorage:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.broken = False

    async def put(self, key: str, data: bytes) -> None:
        if self.broken:
            raise OSError("storage is down")
        self.files[key] = data

    async def get(self, key: str) -> bytes:
        return self.files[key]

    async def delete(self, *keys: str) -> None:
        for key in keys:
            self.files.pop(key, None)


class FakeQueue:
    def __init__(self) -> None:
        self.ids: list[int] = []
        self.fixes: list[int] = []
        self.trials: list[int] = []

    async def enqueue(self, check_id: int) -> None:
        self.ids.append(check_id)

    async def enqueue_fix(self, fix_id: int) -> None:
        self.fixes.append(fix_id)

    async def enqueue_trial(self, trial_id: int) -> None:
        self.trials.append(trial_id)


def issue(number: int = 1, **changes) -> Issue:
    values = {
        "type": "page",
        "severity": Severity.ERROR,
        "message_key": "page.margin",
        "params": {"side": "left", "actual": number, "expected": 30},
        "auto_fixable": True,
        "count": 1,
        "locations": [Location(page=number, heading="1.1", excerpt=SECRET_WORDS)],
    }
    return Issue(**values | changes)


class FakeEngine:
    def __init__(self) -> None:
        self.result = EngineResult(issues=[issue()], page_count=60, report=b"%PDF-report")
        self.jobs = []

    async def __call__(self, job) -> EngineResult:
        self.jobs.append(job)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class Clock:
    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now


class World:
    """Real database and Redis, everything else is replaced."""

    def __init__(self, sessions, redis, cipher) -> None:
        self.sessions, self.redis, self.cipher = sessions, redis, cipher
        self.storage, self.queue, self.engine = FakeStorage(), FakeQueue(), FakeEngine()
        self.clock = Clock()
        self.limit = DailyLimit(LimitRepository(redis), self.clock)
        self.users = UserService(sessions, self.storage)
        self.catalog = CatalogService(sessions, use_drafts=True)
        self.checks = CheckService(sessions, self.storage, self.queue, self.limit)
        self.processor = self.processor_with()
        # Most tests are about paid files. offer_free() turns the free one on.
        self.tariffs = load_tariffs().model_copy(update={"free_fix": FreeFix(enabled=False)})
        self.orders = OrderService(sessions, self.tariffs)
        self.payments = PaymentService(sessions, self.queue, self.tariffs)
        self.fixes = FixService(sessions, self.storage, self.queue, self.checks)
        self.notices = NoticeService(sessions)
        self.access = AccessService(sessions, self.storage)
        self.fix_engine = FakeEngine()
        self.fix_engine.result = FIXED
        self.fixer = FixProcessor(sessions, self.storage, self.queue, self.fix_engine, True)
        self.click = ClickProvider(self.payments, 11, 22, "click-test-key")
        self.payme = PaymeProvider(
            self.payments, self.tariffs, "desk", "Login", "payme-test-key", True
        )

    def services(self, admin_id: int | None = None, **options) -> Services:
        return Services(
            self.users,
            self.catalog,
            self.checks,
            self.orders,
            self.fixes,
            self.payments,
            admin_id,
            access=self.access,
            support=MessageLimit(LimitRepository(self.redis)),
            **options,
        )

    def offer_free(self) -> None:
        tariffs = self.tariffs.model_copy(update={"free_fix": FreeFix(enabled=True)})
        self.orders = OrderService(self.sessions, tariffs)

    async def checked(self, telegram_id: int = 1) -> tuple:
        """A checked work and the id of its student."""
        user = await self.users.get(telegram_id, "uz")
        template_id = await self.add_template(f"Universitet {telegram_id}")
        check_id = await self.checks.submit(user.id, template_id, 55, b"file")
        await self.processor.process(check_id)
        return await self.checks.view(check_id), user.id

    async def new_order(self, telegram_id: int = 1) -> int:
        """A checked work and an unpaid order for it."""
        return (await self.orders.create(*await self.checked(telegram_id))).id

    async def pay(self, order_id: int, transaction_id: str = "t1") -> None:
        """Pay without the protocol of a provider."""
        price = self.tariffs.fix.price
        await self.payments.begin("test", transaction_id, order_id, price, exclusive=False)
        await self.payments.complete("test", transaction_id, money_taken=True)

    def processor_with(self, **options) -> CheckProcessor:
        return CheckProcessor(
            self.sessions, self.storage, self.queue, self.limit, self.engine, True, **options
        )

    async def add_template(self, name: str | None, approve: bool = True, **values) -> int:
        data = {
            "university": {"name": name, "type": "state"} if name else None,
            "lang": "uz-latn",
            "source_name": "Nizom",
            "source_date": date(2025, 1, 1),
            "config": {},
        }
        async with self.sessions.begin() as session:
            service = TemplateService(TemplateRepository(session))
            template = await service.save(TemplateInput.model_validate(data | values))
            if approve:
                await service.approve(template.id)
            return template.id


def open_redis(settings) -> Redis:
    """A separate Redis database, so that the running bot is not disturbed."""
    password = settings.redis_password.get_secret_value()
    return Redis(
        host=settings.redis_host, port=settings.redis_port, password=password, db=TEST_REDIS_DB
    )


@asynccontextmanager
async def world(database):
    settings = load_settings()
    engine = create_engine(database[0])
    redis = open_redis(settings)
    await redis.flushdb()
    try:
        yield World(create_sessions(engine), redis, panel_cipher(settings))
    finally:
        await redis.flushdb()
        await redis.aclose()
        await engine.dispose()


class FakeTelegram(BaseSession):
    """Remembers what the bot sends and answers like Telegram."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list = []
        self.file = b"PK file"
        self.fail_on: dict[type, Exception] = {}
        self._ids = itertools.count(1000)

    async def close(self) -> None:
        pass

    async def stream_content(self, url, headers=None, **_):
        yield self.file

    async def make_request(self, bot, method, **_):
        if error := self.fail_on.get(type(method)):
            raise error
        if isinstance(method, GetFile):
            return File(file_id="f", file_unique_id="f", file_path="documents/f")
        self.sent.append(method)
        if isinstance(method, (SendMessage, SendDocument)):
            chat = Chat(id=method.chat_id, type="private")
            return Message(message_id=next(self._ids), date=NOW, chat=chat).as_(bot)
        if isinstance(method, SendMediaGroup):
            return []
        return True


class Student:
    """Presses buttons and writes to the bot."""

    def __init__(
        self,
        dispatcher,
        services,
        user_id: int = 7,
        lang: str = "uz",
        username: str | None = None,
    ) -> None:
        self.telegram = FakeTelegram()
        self.bot = Bot("42:TEST", session=self.telegram)
        self._dispatcher, self._services = dispatcher, services
        self._user = User(
            id=user_id, is_bot=False, first_name="T", language_code=lang, username=username
        )
        self._chat = Chat(id=user_id, type="private")
        self._ids = itertools.count(1)

    async def _feed(self, **event) -> list:
        before = len(self.telegram.sent)
        self._dispatcher["services"] = self._services
        await self._dispatcher.feed_update(self.bot, Update(update_id=next(self._ids), **event))
        return [m for m in self.telegram.sent[before:] if not isinstance(m, AnswerCallbackQuery)]

    def _message(self, **content) -> Message:
        return Message(
            message_id=next(self._ids),
            date=NOW,
            chat=self._chat,
            from_user=self._user,
            **content,
        )

    async def write(self, text: str) -> list:
        return await self._feed(message=self._message(text=text))

    async def send_file(self, name: str, size: int = 100, mime: str | None = None) -> list:
        document = Document(
            file_id="f", file_unique_id="f", file_name=name, file_size=size, mime_type=mime
        )
        return await self._feed(message=self._message(document=document))

    async def press(self, data: str, message_id: int = 500, text: str = "old") -> list:
        message = Message(message_id=message_id, date=NOW, chat=self._chat, text=text)
        callback = CallbackQuery(
            id="1", from_user=self._user, chat_instance="1", message=message, data=data
        )
        return await self._feed(callback_query=callback)

    async def reply(self, text: str, to: str) -> list:
        """An answer to a message of the bot with the given text."""
        bot = User(id=42, is_bot=True, first_name="Bot")
        replied = Message(message_id=900, date=NOW, chat=self._chat, from_user=bot, text=to)
        return await self._feed(message=self._message(text=text, reply_to_message=replied))

    async def stop_bot(self, stopped: bool = True) -> list:
        """Telegram tells the bot that the student stopped it or started it again."""
        bot = User(id=42, is_bot=True, first_name="Bot")
        member, banned = ChatMemberMember(user=bot), ChatMemberBanned(user=bot, until_date=0)
        update = ChatMemberUpdated(
            chat=self._chat,
            from_user=self._user,
            date=NOW,
            old_chat_member=member if stopped else banned,
            new_chat_member=banned if stopped else member,
        )
        return await self._feed(my_chat_member=update)

    @property
    def alerts(self) -> list[str]:
        return [m.text for m in self.telegram.sent if isinstance(m, AnswerCallbackQuery) and m.text]


def buttons(method) -> dict[str, str]:
    """Texts of inline buttons with their data."""
    return {
        b.text: b.callback_data or b.url for row in method.reply_markup.inline_keyboard for b in row
    }


def text_of(method) -> str:
    if isinstance(method, (EditMessageCaption, SendDocument)):
        return method.caption or ""
    assert isinstance(method, (SendMessage, EditMessageText)), method
    return method.text


def docx(text: str) -> bytes:
    from docx import Document as new_document

    document, output = new_document(), io.BytesIO()
    document.add_paragraph(text)
    document.save(output)
    return output.getvalue()
