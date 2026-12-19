"""Accounts of the panel: docker compose exec api python -m app.create_admin <login> --role admin

--reset gives an existing account a new password and code, --disable closes it.
"""

import argparse
import asyncio
import sys
import time
from getpass import getpass

import segno

from app.config import get_settings
from app.crypto import panel_cipher
from app.db import create_engine, create_sessions
from app.i18n import label
from app.models.enums import AdminRole
from app.services.admin.accounts import LOGIN, MIN_PASSWORD, AccountEditor
from app.services.admin.security import matching_step, new_secret, totp_uri

TRIES = 3


def say(key: str, **params) -> None:
    print(label(f"console.{key}").format(**params))


def ask_password() -> str | None:
    say("password_rule", count=MIN_PASSWORD)
    for _ in range(TRIES):
        password = getpass(label("console.password"))
        if len(password) < MIN_PASSWORD:
            say("password_short")
        elif getpass(label("console.password_again")) != password:
            say("password_differs")
        else:
            return password
    return None


def connect_phone(login: str) -> str | None:
    """Nobody is locked out: the account is saved after the phone has given a right code."""
    secret = new_secret()
    segno.make(totp_uri(login, secret)).terminal(compact=True)
    say("scan", secret=secret)
    for _ in range(TRIES):
        if matching_step(secret, input(label("console.code")), time.time()) is not None:
            return secret
        say("code_wrong")
    return None


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    try:
        editor = AccountEditor(create_sessions(engine), panel_cipher(settings))
        login = args.login.lower()
        if not LOGIN.fullmatch(login):
            say("login_rule")
            return 1
        if args.disable:
            done = await editor.disable(login)
            say("disabled" if done else "unknown", login=login)
            return 0 if done else 1
        known = await editor.exists(login)
        if known != args.reset:
            say("exists" if known else "unknown", login=login)
            return 1
        if not known and not args.role:
            say("role_needed")
            return 1
        password = await asyncio.to_thread(ask_password)
        secret = await asyncio.to_thread(connect_phone, login) if password else None
        if secret is None:
            say("not_saved")
            return 1
        await editor.save(login, password, secret, AdminRole(args.role) if args.role else None)
        say("saved", login=login)
        return 0
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("login")
    parser.add_argument("--role", choices=[role.value for role in AdminRole])
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--reset", action="store_true")
    action.add_argument("--disable", action="store_true")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
