"""Health check of the engine container: python -m app.engine.alive"""

import asyncio
import sys

from app.engine.server import JOB, PORT, RESULT
from app.engine.wire import receive, send


async def is_alive(port: int = PORT, host: str = "127.0.0.1") -> bool:
    async with asyncio.timeout(5):
        reader, writer = await asyncio.open_connection(host, port)
        try:
            await send(writer, {}, JOB)
            return await receive(reader, RESULT) == {}
        finally:
            writer.close()


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(is_alive()) else 1)
