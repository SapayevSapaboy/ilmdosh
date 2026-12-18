import uuid
from dataclasses import dataclass
from datetime import timedelta

from app.db import Sessions
from app.models import TemplateRequest
from app.repositories.users import UserRepository
from app.services.limits import utc_now
from app.storage import Storage

REQUESTS_PER_DAY = 3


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
        key = None
        if data is not None:
            key = f"requests/{uuid.uuid4().hex}{suffix}"
            await self._storage.put(key, data)
        async with self._sessions.begin() as session:
            request = TemplateRequest(user_id=user_id, university_name=university, file_key=key)
            await UserRepository(session).add_request(request)
            return request.id
