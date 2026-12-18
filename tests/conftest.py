import asyncio
import os
import uuid

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import load_settings


async def execute(url, *statements, autocommit=False):
    options = {"isolation_level": "AUTOCOMMIT"} if autocommit else {}
    engine = create_async_engine(url, poolclass=NullPool, **options)
    try:
        async with engine.begin() as connection:
            for statement in statements:
                await connection.execute(text(statement))
    finally:
        await engine.dispose()


@pytest.fixture
def database():
    """A migrated throwaway database on the real server. Enabled by TEST_POSTGRES=1."""
    if os.environ.get("TEST_POSTGRES") != "1":
        pytest.skip("TEST_POSTGRES=1 is not set")
    server_url = load_settings().database_url
    name = f"test_{uuid.uuid4().hex}"
    asyncio.run(execute(server_url, f'CREATE DATABASE "{name}"', autocommit=True))
    url = server_url.set(database=name)
    config = Config("alembic.ini")
    config.attributes["database_url"] = url
    try:
        command.upgrade(config, "head")
        yield url, config
    finally:
        asyncio.run(execute(server_url, f'DROP DATABASE "{name}"', autocommit=True))
