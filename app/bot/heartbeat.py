"""Liveness marker for the bot container, which has no HTTP port."""

import asyncio
import sys
import tempfile
import time
from pathlib import Path

HEARTBEAT_FILE = Path(tempfile.gettempdir()) / "ilmdosh-bot-heartbeat"
INTERVAL_SECONDS = 10
MAX_AGE_SECONDS = 40


async def beat(path: Path = HEARTBEAT_FILE) -> None:
    while True:
        path.touch()  # noqa: ASYNC240 - a tiny local write
        await asyncio.sleep(INTERVAL_SECONDS)


def is_alive(path: Path = HEARTBEAT_FILE) -> bool:
    try:
        return time.time() - path.stat().st_mtime < MAX_AGE_SECONDS
    except FileNotFoundError:
        return False


if __name__ == "__main__":
    sys.exit(0 if is_alive() else 1)
