"""Many large works at the same time, through the real queue, worker, engine and storage.

Run only in a separate project, never next to real works: see docs/RUNBOOK.md
python -m tests.load_test --files 20 --pages 100
"""

import argparse
import asyncio
import io
import sys
import time

from arq import create_pool
from docx import Document
from docx.shared import Pt

from app.config import get_settings
from app.db import create_engine, create_sessions
from app.models.enums import CheckStatus
from app.queue import ArqWorkQueue, redis_settings
from app.repositories.limits import LimitRepository
from app.services.checks import CheckService
from app.services.limits import DailyLimit
from app.services.users import UserService
from app.storage import open_storage
from tests.fakes import World
from tests.thesis import LONG, config

LIMIT_SECONDS = 120


def work(number: int, pages: int) -> bytes:
    """Every page has a heading, text, a table; files differ from each other."""
    document = Document()
    style = document.styles["Normal"]
    style.font.name, style.font.size = "Times New Roman", Pt(14)
    style.paragraph_format.line_spacing = 1.5
    for page in range(pages):
        if page % 10 == 0:
            chapter = document.add_paragraph(f"{page // 10 + 1}-BOB. SINOV BOBI")
            chapter.paragraph_format.page_break_before = page > 0
        heading = document.add_paragraph(f"{page // 10 + 1}.{page % 10 + 1}. Sarlavha {number}")
        heading.paragraph_format.page_break_before = page % 10 > 0
        for part in range(4):
            document.add_paragraph(f"{number}-{page}-{part}. {LONG}")
        document.add_paragraph(f"{page + 1}-jadval. Ko'rsatkichlar")
        table = document.add_table(3, 4, style="Table Grid")
        for index, cell in enumerate(table._cells):
            cell.text = str(number * page + index)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


async def main(files: int, pages: int) -> int:
    settings = get_settings()
    engine = create_engine(settings.database_url)
    redis = await create_pool(redis_settings(settings))
    sessions, storage = create_sessions(engine), open_storage(settings)
    checks = CheckService(
        sessions, storage, ArqWorkQueue(redis), DailyLimit(LimitRepository(redis))
    )
    users = UserService(sessions, storage)
    template_id = await World.add_template(
        _Sessions(sessions), f"Yuklama {time.time()}", config=config().to_json()
    )
    works = [await asyncio.to_thread(work, number, pages) for number in range(files)]
    first = int(time.time())

    async def one(number: int) -> tuple[float, str, int | None]:
        user = await users.get(first + number, "uz")
        started = time.monotonic()
        check_id = await checks.submit(user.id, template_id, 1, works[number])
        while True:
            view = await checks.view(check_id)
            if view.status in (CheckStatus.DONE, CheckStatus.FAILED):
                seconds = time.monotonic() - started
                await checks.delete(view.document_id)
                return seconds, view.status.value, view.page_count
            await asyncio.sleep(0.5)

    results = sorted(await asyncio.gather(*(one(number) for number in range(files))))
    for seconds, status, count in results:
        print(f"{seconds:6.1f} s  {status}  {count} pages")
    await redis.aclose()
    await engine.dispose()
    good = all(s <= LIMIT_SECONDS and status == "done" for s, status, _ in results)
    print("OK" if good else f"FAILED: every file must be ready in {LIMIT_SECONDS} s")
    return 0 if good else 1


class _Sessions:
    """What World.add_template needs."""

    def __init__(self, sessions) -> None:
        self.sessions = sessions


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--files", type=int, default=20)
    parser.add_argument("--pages", type=int, default=100)
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.files, args.pages)))
