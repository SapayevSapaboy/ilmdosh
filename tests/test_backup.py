"""Copies of the database are really restored here."""

import os
import shutil
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from app import backup
from app.crypto import Cipher, DecryptionError
from app.services.limits import TASHKENT
from tests.conftest import execute
from tests.fakes import world

pytestmark = pytest.mark.skipif(not shutil.which("pg_dump"), reason="no PostgreSQL client")
CIPHER = Cipher(b"k" * 32, "backup")


async def count_users(w) -> int:
    async with w.sessions() as session:
        return await session.scalar(text("SELECT count(*) FROM users"))


async def databases(url) -> set[str]:
    engine = backup._connect(url)
    try:
        async with engine.connect() as connection:
            names = await connection.scalars(text("SELECT datname FROM pg_database"))
            return set(names.all())
    finally:
        await engine.dispose()


async def test_copy_is_encrypted_checked_and_restored(database, tmp_path):
    url = database[0]
    async with world(database) as w:
        for telegram_id in (998877665, 2, 3):
            await w.users.get(telegram_id, "uz")
    path = await backup.make(url, CIPHER, tmp_path)
    assert b"PGDMP" not in path.read_bytes() and b"998877665" not in path.read_bytes()

    rows = await backup.check(url, CIPHER, path)
    assert rows["users"] == 3 and rows["alembic_version"] == 1
    # The temporary database of the check is gone.
    assert not any(name.startswith("restore_check_") for name in await databases(url))

    await execute(url, "DELETE FROM users WHERE telegram_id = 2")
    old = await backup.restore(url, CIPHER, path)
    try:
        async with world(database) as w:
            assert await count_users(w) == 3
        async with world((url.set(database=old),)) as w:
            assert await count_users(w) == 2
    finally:
        await execute(url, f'DROP DATABASE "{old}"', autocommit=True)


async def test_bad_copy_does_not_touch_the_database(database, tmp_path):
    url = database[0]
    path = await backup.make(url, CIPHER, tmp_path)

    renamed = path.rename(tmp_path / "other.dump.enc")
    with pytest.raises(DecryptionError):
        await backup.restore(url, CIPHER, renamed)
    for content in (b'{"users": 5}\nnot a dump', b"{}\n"):
        renamed.write_bytes(CIPHER.encrypt(content, renamed.name))
        with pytest.raises(backup.BackupError):
            await backup.restore(url, CIPHER, renamed)
    assert [name for name in await databases(url) if url.database in name] == [url.database]


async def test_copy_with_other_numbers_is_refused(database, tmp_path):
    url = database[0]
    path = await backup.make(url, CIPHER, tmp_path)
    _, _, dump = CIPHER.decrypt(path.read_bytes(), path.name).partition(b"\n")
    path.write_bytes(CIPHER.encrypt(b'{"users": 5}\n' + dump, path.name))
    with pytest.raises(backup.BackupError, match="differs"):
        await backup.check(url, CIPHER, path)


def test_old_copies_are_deleted_but_never_all(tmp_path):
    now = datetime.now().timestamp()
    for day in range(20):
        path = tmp_path / f"2026-01-{20 - day:02}-030000.dump.enc"
        path.write_bytes(b"")
        moment = now - day * 86400 - 60
        os.utime(path, (moment, moment))
    assert backup.is_fresh(tmp_path, now)
    assert backup.forget_old(tmp_path, now) == 6 and len(backup.copies(tmp_path)) == 14
    later = now + 365 * 86400
    assert not backup.is_fresh(tmp_path, later)
    backup.forget_old(tmp_path, later)
    assert [p.name[:10] for p in backup.copies(tmp_path)] == [
        "2026-01-18",
        "2026-01-19",
        "2026-01-20",
    ]


def test_copies_are_made_at_night():
    evening = datetime(2026, 1, 1, 23, 0, tzinfo=TASHKENT)
    assert backup.seconds_to_night(evening) == timedelta(hours=4).total_seconds()
    assert backup.seconds_to_night(evening.replace(hour=3)) == timedelta(days=1).total_seconds()
