from typing import Any

from arq.connections import RedisSettings

from app.config import get_settings

_settings = get_settings()


async def ping(ctx: dict[str, Any]) -> str:
    """Placeholder job: arq refuses to start without any registered function."""
    return "pong"


class WorkerSettings:
    functions = [ping]
    redis_settings = RedisSettings(host=_settings.redis_host, port=_settings.redis_port)
    health_check_interval = 10
