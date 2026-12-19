import uuid
from dataclasses import dataclass
from datetime import timedelta

from app.db import Sessions
from app.models import TemplateRequest
from app.repositories.users import UserRepository
from app.services.limits import utc_now
from app.storage import Storage

REQUESTS_PER_DAY = 3
# The document of a requirement is deleted this long after the request was closed,
KEEP_CLOSED = timedelta(days=30)
# or was sent, even if nobody has answered.
KEEP_OPEN = timedelta(days=180)


@dataclass(frozen=True)
class UserView:
    id: int
    lang: str
    consented: bool
    university_id: int | None


class UserService:
    def __init__(self, sessions: Sessions, storage: Storage) -> None:
        self._sessions = sessions
        self._storage = storage

    async def get(self, telegram_id: int, lang: str | None) -> UserView:
        async with self._sessions.begin() as session:
            lang = lang if lang in ("uz", "ru") else "uz"
            user = await UserRepository(session).get_or_create(telegram_id, lang)
            return UserView(user.id, user.lang, user.consent_at is not None, user.university_id)

    async def set_language(self, user_id: int, lang: str) -> None:
        await self._update(user_id, lang=lang)

    async def give_consent(self, user_id: int) -> None:
        await self._update(user_id, consent_at=utc_now())

    async def set_university(self, user_id: int, university_id: int) -> None:
        await self._update(user_id, university_id=university_id)

    async def _update(self, user_id: int, **values) -> None:
        async with self._sessions.begin() as session:
            user = await UserRepository(session).get(user_id)
            for name, value in values.items():
                setattr(user, name, value)

    async def can_request_template(self, user_id: int) -> bool:
        since = utc_now() - timedelta(days=1)
        async with self._sessions() as session:
            return await UserRepository(session).requests_since(user_id, since) < REQUESTS_PER_DAY

    async def request_template(
        self, user_id: int, university: str, data: bytes | None, suffix: str = ""
    ) -> int:
        """Ask the administrator to add a university. Returns the number of the request."""
        key = None if data is None else f"requests/{uuid.uuid4().hex}{suffix}"
        # The row comes first: a file without a row would never be deleted.
        async with self._sessions.begin() as session:
            request = TemplateRequest(user_id=user_id, university_name=university, file_key=key)
            await UserRepository(session).add_request(request)
        if key is not None:
            try:
                await self._storage.put(key, data)
            except BaseException:
                async with self._sessions.begin() as session:
                    await session.delete(request)
                raise
        return request.id

    async def purge_requests(self) -> int:
        """Delete old documents of requirements. The requests themselves stay."""
        now = utc_now()
        async with self._sessions.begin() as session:
            repository = UserRepository(session)
            outdated = await repository.outdated_requests(now - KEEP_CLOSED, now - KEEP_OPEN)
            for request in outdated:
                await self._storage.delete(request.file_key)
                request.file_key = None
            return len(outdated)
