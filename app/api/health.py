from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter()


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    checks = await request.app.state.health_service.check()
    healthy = all(checks.values())
    return JSONResponse(
        {
            "status": "ok" if healthy else "error",
            "checks": {name: "ok" if passed else "error" for name, passed in checks.items()},
        },
        status_code=200 if healthy else 503,
    )
