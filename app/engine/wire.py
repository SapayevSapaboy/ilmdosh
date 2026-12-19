"""How the worker and the engine exchange files: a line with names and sizes, then the bytes."""

import asyncio
import json

LIMIT_BYTES = 200 * 1024 * 1024
HEADER_BYTES = 4096


class WireError(Exception):
    pass


async def send(
    writer: asyncio.StreamWriter, files: dict[str, bytes], allowed: frozenset[str]
) -> None:
    assert files.keys() <= allowed
    header = json.dumps({name: len(data) for name, data in files.items()})
    writer.write(header.encode() + b"\n")
    for data in files.values():
        writer.write(data)
    await writer.drain()


async def receive(reader: asyncio.StreamReader, allowed: frozenset[str]) -> dict[str, bytes]:
    """The other side may have been taken over by a file, so nothing it says is trusted."""
    try:
        header = json.loads(await reader.readuntil(b"\n"))
        if not isinstance(header, dict) or not header.keys() <= allowed:
            raise WireError("names")
        if any(type(size) is not int or size < 0 for size in header.values()):
            raise WireError("sizes")
        if sum(header.values()) > LIMIT_BYTES:
            raise WireError("too much")
        return {name: await reader.readexactly(size) for name, size in header.items()}
    except (ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        raise WireError("broken") from None
