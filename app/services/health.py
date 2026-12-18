import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping

logger = logging.getLogger(__name__)

Probe = Callable[[], Awaitable[None]]


class HealthService:
    def __init__(self, probes: Mapping[str, Probe], timeout: float = 3.0) -> None:
        self._probes = probes
        self._timeout = timeout

    async def check(self) -> dict[str, bool]:
        results = await asyncio.gather(*(self._run(n, p) for n, p in self._probes.items()))
        return dict(zip(self._probes, results, strict=True))

    async def _run(self, name: str, probe: Probe) -> bool:
        try:
            async with asyncio.timeout(self._timeout):
                await probe()
        except Exception as exc:
            # Only the type: messages may contain connection details.
            logger.warning("Health probe %s failed: %s", name, type(exc).__name__)
            return False
        return True
