"""Encrypted copies of the database: python -m app.backup <command>

daily           make a copy every night and prove that it can be restored
now             make a copy at once
list            show the copies
check [file]    restore a copy (the last one) into a temporary database and compare it
restore <file> --yes    replace the database; the old one is kept under another name
"""

import argparse
import asyncio
import json
import logging
import os
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from redis.asyncio import Redis
from sqlalchemy import URL, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.crypto import Cipher, cipher_of
from app.errors import collect, ship
from app.logs import log_failure, setup_logging
from app.services.limits import TASHKENT

logger = logging.getLogger(__name__)

FOLDER = Path("/backups")
HOUR = 3
KEEP = timedelta(days=14)
# Never deleted by age, so that a server that was off for long does not lose everything.
KEEP_LAST = 3
# A little more than a day: the copy of this night may still be made.
FRESH = timedelta(hours=26)
RETRY_SECONDS = 1800
SUFFIX = ".dump.enc"


class BackupError(Exception):
    """The message is ours and holds no data."""


async def _tool(url: URL, name: str, *args: str) -> bytes:
    env = {"PATH": os.environ["PATH"], "PGPASSWORD": url.password or ""}
    address = ["-h", url.host, "-p", str(url.port or 5432), "-U", url.username]
    process = await asyncio.create_subprocess_exec(
        name, *address, *args, env=env, stdout=-1, stderr=asyncio.subprocess.DEVNULL
    )
    output, _ = await process.communicate()
    if process.returncode:
        raise BackupError(f"{name} has failed")
    return output


def _connect(url: URL, **options):
    return create_async_engine(url, poolclass=NullPool, hide_parameters=True, **options)


async def _count(connection: AsyncConnection) -> dict[str, int]:
    names = await connection.scalars(
        text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")
    )
    return {
        name: await connection.scalar(text(f'SELECT count(*) FROM public."{name}"'))
        for name in names.all()
    }


async def _admin(url: URL, *statements: str) -> None:
    engine = _connect(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            for statement in statements:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


async def make(url: URL, cipher: Cipher, folder: Path = FOLDER) -> Path:
    """The numbers of rows are counted in the same moment of the database as the copy."""
    engine = _connect(url, isolation_level="REPEATABLE READ")
    try:
        async with engine.connect() as connection:
            snapshot = await connection.scalar(text("SELECT pg_export_snapshot()"))
            rows = await _count(connection)
            dump = await _tool(url, "pg_dump", "-Fc", f"--snapshot={snapshot}", url.database)
    finally:
        await engine.dispose()
    path = folder / f"{datetime.now(TASHKENT):%Y-%m-%d-%H%M%S}{SUFFIX}"
    data = cipher.encrypt(json.dumps(rows).encode() + b"\n" + dump, path.name)
    part = path.with_suffix(".part")
    await asyncio.to_thread(part.write_bytes, data)
    part.replace(path)
    return path


def copies(folder: Path = FOLDER) -> list[Path]:
    """The oldest first: names begin with the time."""
    return sorted(folder.glob(f"*{SUFFIX}"))


def forget_old(folder: Path = FOLDER, now: float | None = None) -> int:
    border, count = (now or time.time()) - KEEP.total_seconds(), 0
    for path in copies(folder)[:-KEEP_LAST]:
        if path.stat().st_mtime < border:
            path.unlink()
            count += 1
    return count


def is_fresh(folder: Path = FOLDER, now: float | None = None) -> bool:
    last = copies(folder)[-1:]
    border = (now or time.time()) - FRESH.total_seconds()
    return bool(last) and last[0].stat().st_mtime > border


async def _restore_into(url: URL, cipher: Cipher, path: Path, name: str) -> dict[str, int]:
    """Fill a new database and compare it with the numbers inside the copy."""
    data = cipher.decrypt(await asyncio.to_thread(path.read_bytes), path.name)
    expected, _, dump = data.partition(b"\n")
    await _admin(url, f'CREATE DATABASE "{name}"')
    with tempfile.NamedTemporaryFile() as file:
        await asyncio.to_thread(Path(file.name).write_bytes, dump)
        await _tool(url, "pg_restore", "--no-owner", "--exit-on-error", "-d", name, file.name)
    engine = _connect(url.set(database=name))
    try:
        async with engine.connect() as connection:
            rows = await _count(connection)
    finally:
        await engine.dispose()
    if rows != json.loads(expected):
        raise BackupError("the restored database differs from the copy")
    return rows


async def check(url: URL, cipher: Cipher, path: Path) -> dict[str, int]:
    name = f"restore_check_{uuid.uuid4().hex[:8]}"
    try:
        return await _restore_into(url, cipher, path, name)
    finally:
        await _admin(url, f'DROP DATABASE IF EXISTS "{name}"')


async def restore(url: URL, cipher: Cipher, path: Path) -> str:
    """The database is replaced only after the copy has been read. Returns the old one's name."""
    mark = uuid.uuid4().hex[:8]
    new, old = f"{url.database}_new_{mark}", f"{url.database}_old_{mark}"
    try:
        await _restore_into(url, cipher, path, new)
    except BaseException:
        await _admin(url, f'DROP DATABASE IF EXISTS "{new}"')
        raise
    await _admin(
        url,
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        f"WHERE datname = '{url.database}' AND pid <> pg_backend_pid()",
        f'ALTER DATABASE "{url.database}" RENAME TO "{old}"',
        f'ALTER DATABASE "{new}" RENAME TO "{url.database}"',
    )
    return old


def seconds_to_night(now: datetime) -> float:
    night = now.replace(hour=HOUR, minute=0, second=0, microsecond=0)
    return ((night if night > now else night + timedelta(days=1)) - now).total_seconds()


async def daily(url: URL, cipher: Cipher, redis: Redis, folder: Path = FOLDER) -> None:
    errors = collect("backup")
    while True:
        pause = 0.0 if not is_fresh(folder) else seconds_to_night(datetime.now(TASHKENT))
        await asyncio.sleep(pause)
        try:
            path = await make(url, cipher, folder)
            rows = await check(url, cipher, path)
            logger.info("Copy %s is ready and restored: %s rows", path.name, sum(rows.values()))
            forget_old(folder)
        except Exception as exc:
            log_failure(logger, "Copy of the database", exc)
            await asyncio.sleep(RETRY_SECONDS)
        try:
            await ship(errors, redis)
        except Exception as exc:
            logger.warning("Errors are not sent yet: %s", type(exc).__name__)


async def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    url, cipher = settings.database_url, cipher_of(settings, "backup")
    if args.command == "daily":
        password = settings.redis_password.get_secret_value()
        redis = Redis(host=settings.redis_host, port=settings.redis_port, password=password)
        await daily(url, cipher, redis)
    if args.command == "list":
        for path in copies():
            print(f"{path.name}  {path.stat().st_size / 1024:.0f} KB")
        return 0
    if args.command == "now":
        path = await make(url, cipher)
        print(path.name)
        return 0
    path = FOLDER / args.file if args.file else next(reversed(copies()), None)
    if path is None or not path.is_file():
        print("There is no such copy", file=sys.stderr)
        return 1
    if args.command == "check":
        rows = await check(url, cipher, path)
        print(f"{path.name}: restored, {len(rows)} tables, {sum(rows.values())} rows")
        return 0
    if not args.file or not args.yes:
        print("Name the copy and add --yes: the database will be replaced", file=sys.stderr)
        return 1
    print(f"Restored. The old database is kept as {await restore(url, cipher, path)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["daily", "now", "list", "check", "restore", "fresh"])
    parser.add_argument("file", nargs="?")
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()
    if args.command == "fresh":  # For the health check of the container.
        return 0 if is_fresh() else 1
    setup_logging("INFO")
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
