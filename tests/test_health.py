import asyncio

import httpx
from fastapi import FastAPI

from app.api.health import router
from app.services.health import HealthService


async def passing() -> None:
    return None


async def failing() -> None:
    raise ConnectionError("password=hunter2")


async def hanging() -> None:
    await asyncio.sleep(60)


async def request_health(path: str = "/health", **probes) -> httpx.Response:
    app = FastAPI()
    app.include_router(router)
    app.state.health_service = HealthService(probes, timeout=0.05)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


async def test_all_healthy():
    response = await request_health(database=passing, redis=passing, storage=passing)
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "checks": {"database": "ok", "redis": "ok", "storage": "ok"},
    }


async def test_docker_does_not_stop_the_api_because_of_the_worker():
    probes = {"database": passing, "redis": passing, "storage": passing, "worker": failing}
    assert (await request_health(**probes)).json()["checks"]["worker"] == "error"
    own = await request_health("/health/api", **probes)
    assert own.status_code == 200 and "worker" not in own.json()["checks"]


async def test_failed_and_hanging_probes_are_reported(caplog):
    response = await request_health(database=failing, redis=passing, storage=hanging)
    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "checks": {"database": "error", "redis": "ok", "storage": "error"},
    }
    assert "hunter2" not in response.text + caplog.text
