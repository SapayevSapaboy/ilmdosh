import asyncio

import pytest
from alembic import command
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.models import Base
from tests.conftest import execute


async def table_names(url) -> set[str]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return set(await connection.run_sync(lambda c: inspect(c).get_table_names()))
    finally:
        await engine.dispose()


def test_upgrade_matches_models_and_downgrade_is_clean(database):
    url, config = database
    command.check(config)
    assert asyncio.run(table_names(url)) == set(Base.metadata.tables) | {"alembic_version"}
    command.downgrade(config, "base")
    assert asyncio.run(table_names(url)) == {"alembic_version"}


USER = "INSERT INTO users (telegram_id) VALUES (1)"
ORDER = "INSERT INTO orders (user_id, tariff, price) VALUES (1, 'fix', 49000)"
PAYMENT = (
    "INSERT INTO payments (order_id, provider, transaction_id, amount, status) "
    "VALUES (1, 'click', 't1', 49000, 'paid')"
)
TEMPLATE = "INSERT INTO templates (lang, version, config) VALUES ('uz-latn', 1, '{}')"


@pytest.mark.parametrize(
    ("setup", "rejected"),
    [
        ([USER], USER),
        ([USER, ORDER, PAYMENT], PAYMENT),
        ([TEMPLATE], TEMPLATE),
        ([TEMPLATE], "UPDATE templates SET status = 'unknown'"),
        ([TEMPLATE], "UPDATE templates SET status = 'approved'"),
        ([TEMPLATE], "UPDATE templates SET status = 'approved', source_name = 'x'"),
    ],
    ids=[
        "telegram_id",
        "transaction_id",
        "common_template_version",
        "template_status",
        "approved_without_source",
        "approved_without_source_date",
    ],
)
def test_database_rejects(database, setup, rejected):
    url, _ = database
    asyncio.run(execute(url, *setup))
    with pytest.raises(IntegrityError):
        asyncio.run(execute(url, rejected))
