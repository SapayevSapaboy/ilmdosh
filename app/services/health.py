import asyncio
import logging
from collections.abc import Awaitable, Callable, Collection, Mapping

from app.repositories.health import HealthRepository

logger = logging.getLogger(__name__)

Probe = Callable[[], Awaitable[None]]
# Without these the api itself cannot work.
OWN = ("database", "redis", "storage")


def all_probes(repository: HealthRepository) -> dict[str, Probe]:
    return {
        "database": repository.ping_database,
        "redis": repository.ping_redis,
        "storage": repository.ping_storage,
        "worker": repository.ping_worker,
        "engine": repository.ping_engine,
    }


class HealthService:
    def __init__(self, probes: Mapping[str, Probe], timeout: float = 3.0) -> None:
        self._probes = probes
        self._timeout = timeout

    async def check(self, names: Collection[str] | None = None) -> dict[str, bool]:
        """Of all services, or only of the named ones."""
        probes = {n: p for n, p in self._probes.items() if names is None or n in names}
        results = await asyncio.gather(*(self._run(n, p) for n, p in probes.items()))
        return dict(zip(probes, results, strict=True))

    async def _run(self, name: str, probe: Probe) -> bool:
        try:
            async with asyncio.timeout(self._timeout):
                await probe()
        except Exception as exc:
            # Only the type: messages may contain connection details.
            logger.warning("Health probe %s failed: %s", name, type(exc).__name__)
            return False
        return True
