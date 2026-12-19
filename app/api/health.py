from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.services.health import OWN

router = APIRouter()


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    """The whole system, for the service that watches it from outside."""
    return _answer(await request.app.state.health_service.check())


@router.get("/health/api")
async def own_health(request: Request) -> JSONResponse:
    """For Docker: payments and the panel work even while the worker does not."""
    return _answer(await request.app.state.health_service.check(OWN))


def _answer(checks: dict[str, bool]) -> JSONResponse:
    healthy = all(checks.values())
    return JSONResponse(
        {
            "status": "ok" if healthy else "error",
            "checks": {name: "ok" if passed else "error" for name, passed in checks.items()},
        },
        status_code=200 if healthy else 503,
    )
