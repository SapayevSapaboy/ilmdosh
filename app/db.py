from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@asynccontextmanager
async def transaction(url: URL) -> AsyncIterator[AsyncSession]:
    """One-off transaction for command line jobs."""
    engine = create_async_engine(url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session, session.begin():
            yield session
    finally:
        await engine.dispose()
