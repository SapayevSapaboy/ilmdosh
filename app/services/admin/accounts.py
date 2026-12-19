"""Who may enter the panel: password, one-time code, limits of attempts, sessions."""

import asyncio
import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass
from functools import lru_cache

from app.crypto import Cipher
from app.db import Sessions
from app.models import Admin
from app.models.enums import AdminRole
from app.repositories.admins import AdminRepository, SessionRepository
from app.services.admin.security import check_password, hash_password, matching_step, new_secret
from app.services.audit import write_audit
from app.services.refused import Refused

IDLE_SECONDS = 2 * 3600
SESSION_SECONDS = 12 * 3600
WINDOW_SECONDS = 15 * 60
# Attempts within the window.
PER_LOGIN_AND_ADDRESS = 5
PER_ADDRESS = 20
PER_LOGIN = 30
MIN_PASSWORD = 12
LOGIN = re.compile(r"[a-z0-9._-]{3,64}")


@dataclass(frozen=True)
class Account:
    id: int
    login: str
    role: AdminRole
    csrf: str

    @property
    def is_admin(self) -> bool:
        return self.role == AdminRole.ADMIN

    @property
    def actor(self) -> str:
        return f"panel:{self.login}"


@lru_cache
def _unknown() -> tuple[str, str]:
    """Checked when there is no such login, so that the answer takes the same time."""
    return hash_password(secrets.token_hex()), new_secret()


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _credentials(admin: Admin) -> str:
    """Changes with the password, which ends the sessions opened before."""
    return _digest(admin.password_hash + admin.totp_secret)


class AccountService:
    def __init__(
        self, sessions: Sessions, logins: SessionRepository, cipher: Cipher, clock=time.time
    ) -> None:
        self._sessions = sessions
        self._cipher = cipher
        self._logins = logins
        self._clock = clock

    async def login(self, login: str, password: str, code: str, address: str) -> str:
        """Returns the token of a new session. Raises Refused: "login" or "attempts"."""
        login = login.strip().lower()
        pair = _digest(f"{login} {address}")
        limits = {
            pair: PER_LOGIN_AND_ADDRESS,
            _digest(f"address {address}"): PER_ADDRESS,
            _digest(f"login {login}"): PER_LOGIN,
        }
        counts = [await self._logins.hit(key, WINDOW_SECONDS) for key in limits]
        if any(n > limit for n, limit in zip(counts, limits.values(), strict=True)):
            raise Refused("attempts")
        async with self._sessions.begin() as session:
            repository = AdminRepository(session)
            admin = await repository.by_login(login)
            stored, secret = (
                (admin.password_hash, self._cipher.decrypt_text(admin.totp_secret, login))
                if admin
                else await asyncio.to_thread(_unknown)
            )
            known = await asyncio.to_thread(check_password, password, stored)
            step = matching_step(secret, code, self._clock())
            if not (admin and admin.is_active and known and step is not None):
                raise Refused("login")
            if not await repository.use_code(admin.id, step):
                raise Refused("login")
            write_audit(session, f"panel:{login}", "admin.login", "admin", admin.id)
        await self._logins.forget(pair)
        token = secrets.token_urlsafe(32)
        data = {
            "id": admin.id,
            "csrf": secrets.token_urlsafe(24),
            "until": self._clock() + SESSION_SECONDS,
            "credentials": _credentials(admin),
        }
        await self._logins.save(_digest(token), data, IDLE_SECONDS)
        return token

    async def current(self, token: str | None) -> Account | None:
        if not token:
            return None
        key = _digest(token)
        data = await self._logins.get(key)
        if data is None:
            return None
        left = int(data["until"] - self._clock())
        async with self._sessions() as session:
            admin = await AdminRepository(session).get(data["id"])
        same = admin is not None and hmac.compare_digest(_credentials(admin), data["credentials"])
        if left <= 0 or not same or not admin.is_active:
            await self._logins.delete(key)
            return None
        await self._logins.extend(key, min(IDLE_SECONDS, left))
        return Account(admin.id, admin.login, admin.role, data["csrf"])

    async def logout(self, token: str) -> None:
        await self._logins.delete(_digest(token))


class AccountEditor:
    """Accounts are changed only from the command line of the server."""

    def __init__(self, sessions: Sessions, cipher: Cipher) -> None:
        self._sessions = sessions
        self._cipher = cipher

    async def save(self, login: str, password: str, secret: str, role: AdminRole | None) -> None:
        """Create an account (a role is needed), or change the password of an existing one."""
        hashed = await asyncio.to_thread(hash_password, password)
        secret = self._cipher.encrypt_text(secret, login)
        async with self._sessions.begin() as session:
            repository = AdminRepository(session)
            admin = await repository.by_login(login)
            action = "admin.created" if admin is None else "admin.reset"
            if admin is None:
                admin = Admin(login=login, role=role, password_hash=hashed, totp_secret=secret)
                await repository.add(admin)
            admin.password_hash, admin.totp_secret, admin.totp_step = hashed, secret, 0
            admin.role, admin.is_active = role or admin.role, True
            write_audit(session, "console", action, "admin", admin.id)

    async def exists(self, login: str) -> bool:
        async with self._sessions() as session:
            return await AdminRepository(session).by_login(login) is not None

    async def disable(self, login: str) -> bool:
        async with self._sessions.begin() as session:
            admin = await AdminRepository(session).by_login(login)
            if admin is None:
                return False
            admin.is_active = False
            write_audit(session, "console", "admin.disabled", "admin", admin.id)
            return True
