"""One student who sends a lot must not take the places of the others."""

from collections import Counter
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from aiogram.fsm.storage.base import BaseEventIsolation, StorageKey

# One is handled, the others wait for it. Nobody presses more buttons than this in earnest.
UPDATES_PER_STUDENT = 5


class TooManyUpdates(Exception):
    """This update is dropped."""


class FairIsolation(BaseEventIsolation):
    """Updates of one student wait for each other, but only a few of them."""

    def __init__(self, inner: BaseEventIsolation, limit: int = UPDATES_PER_STUDENT) -> None:
        self._inner, self._limit = inner, limit
        self._present: Counter[StorageKey] = Counter()

    @asynccontextmanager
    async def lock(self, key: StorageKey) -> AsyncGenerator[None, None]:
        if self._present[key] >= self._limit:
            raise TooManyUpdates
        self._present[key] += 1
        try:
            async with self._inner.lock(key):
                yield None
        finally:
            self._present[key] -= 1
            if not self._present[key]:
                del self._present[key]

    async def close(self) -> None:
        await self._inner.close()
