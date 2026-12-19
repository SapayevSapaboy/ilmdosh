"""Everything that is kept is encrypted, and is deleted when its time is over."""

import os
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.config import load_settings
from app.crypto import MAGIC, Cipher, DecryptionError, panel_cipher
from app.encrypt_stored import encrypt_codes, encrypt_files
from app.services.checks import KEEP_DAYS
from app.services.users import UserService
from app.storage import EncryptedStorage, S3Storage, open_storage
from app.worker.main import purge
from tests.fakes import SECRET_WORDS, FakeStorage, world

CIPHER = Cipher(b"k" * 32, "files")
real = pytest.mark.skipif(os.environ.get("TEST_POSTGRES") != "1", reason="needs the services")


async def test_storage_sees_only_encrypted_files():
    inner = FakeStorage()
    storage = EncryptedStorage(inner, CIPHER)
    await storage.put("a", SECRET_WORDS.encode())
    await storage.put("b", SECRET_WORDS.encode())
    assert SECRET_WORDS.encode() not in inner.files["a"] + inner.files["b"]
    assert inner.files["a"] != inner.files["b"]
    assert await storage.get("a") == SECRET_WORDS.encode()
    # A file put in the place of another one, a changed and an unencrypted one are refused.
    inner.files["a"] = inner.files["b"]
    inner.files["c"] = inner.files["b"][:-1] + b"?"
    inner.files["d"] = b"PK plain"
    inner.files["e"] = MAGIC
    for key in "acde":
        with pytest.raises(DecryptionError):
            await storage.get(key)


def test_every_purpose_and_key_is_separate():
    sealed = CIPHER.encrypt(b"x", "a")
    for other in (Cipher(b"k" * 32, "backup"), Cipher(b"z" * 32, "files")):
        with pytest.raises(DecryptionError):
            other.decrypt(sealed, "a")
    with pytest.raises(DecryptionError):
        CIPHER.decrypt_text("PLAINSECRET", "a")


@real
async def test_real_storage_keeps_and_deletes_files():
    settings, key = load_settings(), f"tests/{uuid.uuid4().hex}"
    storage = open_storage(settings)
    await storage.put(key, b"data")
    try:
        assert await storage.get(key) == b"data"
        assert (await S3Storage(settings).get(key)).startswith(MAGIC)
    finally:
        await storage.delete(key, key + "-missing")
    with pytest.raises(Exception, match="NoSuchKey"):
        await storage.get(key)


@real
async def test_old_files_are_encrypted_once():
    settings, prefix = load_settings(), f"tests/{uuid.uuid4().hex}/"
    plain, keys = S3Storage(settings), [f"{prefix}{n}" for n in range(3)]
    try:
        for key in keys:
            await plain.put(key, b"PK old")
        assert await encrypt_files(settings, prefix) == 3
        assert await encrypt_files(settings, prefix) == 0
        assert [await open_storage(settings).get(key) for key in keys] == [b"PK old"] * 3
    finally:
        await plain.delete(*keys)


async def test_old_codes_of_the_panel_are_encrypted_once(database):
    cipher = panel_cipher(load_settings())
    async with world(database) as w:
        async with w.sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO admins (login, password_hash, totp_secret, role) "
                    "VALUES ('ali', 'x', 'ABCDEF', 'admin')"
                )
            )
        assert await encrypt_codes(database[0], cipher) == 1
        assert await encrypt_codes(database[0], cipher) == 0
        async with w.sessions() as session:
            stored = await session.scalar(text("SELECT totp_secret FROM admins"))
        assert "ABCDEF" not in stored and cipher.decrypt_text(stored, "ali") == "ABCDEF"


async def age(w, table: str, column: str, days: float) -> None:
    async with w.sessions.begin() as session:
        await session.execute(
            text(f"UPDATE {table} SET {column} = {column} - CAST(:age AS interval)"),
            {"age": timedelta(days=days)},
        )


async def test_expired_works_disappear_with_every_file(database):
    async with world(database) as w:
        order_id = await w.new_order()
        await w.pay(order_id)
        await w.fixer.process(w.queue.fixes[0])
        assert len(w.storage.files) == 4  # The work, its report, the fixed file and its changes.
        ctx = {"checks": w.checks, "trials": NoTrials(), "users": w.users}
        await age(w, "documents", "delete_at", KEEP_DAYS - 0.1)
        await purge(ctx)
        assert len(w.storage.files) == 4
        await age(w, "documents", "delete_at", 0.2)
        await purge(ctx)
        assert w.storage.files == {}
        async with w.sessions() as session:
            for table in ("documents", "checks", "fixes"):
                assert await session.scalar(text(f"SELECT count(*) FROM {table}")) == 0


class NoTrials:
    async def purge(self) -> int:
        return 0


async def test_documents_of_requests_are_deleted(database):
    async with world(database) as w:
        user = await w.users.get(1, "uz")
        await w.users.request_template(user.id, "Birinchi", b"%PDF", ".pdf")
        await w.users.request_template(user.id, "Ikkinchi", None)

        async def files_after(column: str, days: float) -> int:
            await age(w, "template_requests", column, days)
            await w.users.purge_requests()
            return len(w.storage.files)

        assert await files_after("created_at", 179) == 1
        assert await files_after("created_at", 2) == 0
        assert await w.users.purge_requests() == 0

        await w.users.request_template(user.id, "Uchinchi", b"%PDF", ".pdf")
        async with w.sessions.begin() as session:
            await session.execute(text("UPDATE template_requests SET closed_at = now()"))
        assert await files_after("closed_at", 29) == 1
        assert await files_after("closed_at", 2) == 0
        async with w.sessions() as session:
            query = "SELECT count(*), count(file_key) FROM template_requests"
            assert tuple((await session.execute(text(query))).one()) == (3, 0)


async def test_request_without_its_file_is_not_kept(database):
    async with world(database) as w:
        user = await w.users.get(1, "uz")
        w.storage.broken = True
        with pytest.raises(OSError):
            await UserService(w.sessions, w.storage).request_template(user.id, "OTM", b"x", ".pdf")
        async with w.sessions() as session:
            assert await session.scalar(text("SELECT count(*) FROM template_requests")) == 0
