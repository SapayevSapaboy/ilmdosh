"""Opening a file of a student from the panel. Only the student can allow it, in the bot."""

from datetime import datetime, timedelta

from app.db import Sessions
from app.models import Document, FileAccess, Notice, User
from app.models.enums import AccessStatus, CheckStatus, FixStatus, NoticeKind
from app.repositories.panel import PanelRepository
from app.services.audit import write_audit
from app.services.limits import utc_now
from app.services.refused import Refused
from app.storage import Storage

ACCESS_TIME = timedelta(days=3)
# Why the administrator asks: keys of "access_reason.*" in the languages of the bot.
REASONS = ("error", "quality", "complaint")
KINDS = {"source": "asl", "report": "hisobot", "fixed": "tuzatilgan", "changes": "ozgarishlar"}


def is_open(access: FileAccess, now: datetime | None = None) -> bool:
    if access.status != AccessStatus.ALLOWED or access.answered_at is None:
        return False
    return access.answered_at + ACCESS_TIME > (now or utc_now())


def blocks_asking(access: FileAccess) -> bool:
    """An unanswered or a refused question is not asked again."""
    return access.status != AccessStatus.ALLOWED or is_open(access)


class AccessService:
    def __init__(self, sessions: Sessions, storage: Storage) -> None:
        self._sessions = sessions
        self._storage = storage

    async def ask(self, document_id: int, reason: str, actor: str) -> None:
        if reason not in REASONS:
            raise Refused("reason")
        async with self._sessions.begin() as session:
            # The lock keeps two presses from asking twice.
            document = await session.get(Document, document_id, with_for_update=True)
            if document is None:
                raise Refused("gone")
            if any(map(blocks_asking, await PanelRepository(session).access(document_id))):
                raise Refused("asked")
            access = FileAccess(document_id=document_id, actor=actor, reason=reason)
            session.add(access)
            await session.flush()
            session.add(Notice(kind=NoticeKind.FILE_ACCESS, access_id=access.id))
            write_audit(session, actor, "file.asked", "document", document_id)

    async def answer(self, access_id: int, user_id: int, allow: bool) -> AccessStatus | None:
        """The student answers, or takes the permission back. None: there is nothing to answer."""
        async with self._sessions.begin() as session:
            access = await session.get(FileAccess, access_id, with_for_update=True)
            if access is None:
                return None
            document = await session.get_one(Document, access.document_id)
            if document.user_id != user_id:
                return None
            wanted = AccessStatus.ALLOWED if allow else AccessStatus.DENIED
            if access.status in (wanted, AccessStatus.DENIED):
                return access.status
            access.status, access.answered_at = wanted, utc_now()
            user = await session.get_one(User, user_id)
            write_audit(session, f"user:{user.id}", f"file.{wanted.value}", "document", document.id)
            return access.status

    async def open(
        self, document_id: int, kind: str, item_id: int | None, actor: str
    ) -> tuple[str, bytes]:
        """The name and the content. item_id: the fix, for a fixed file and its changes."""
        async with self._sessions.begin() as session:
            repository = PanelRepository(session)
            document = await session.get(Document, document_id)
            found = await repository.access(document_id)
            if document is None or not any(map(is_open, found)):
                raise Refused("not_allowed")
            key = await self._key(repository, document, kind, item_id)
            if key is None:
                raise Refused("gone")
            # The record is kept even when the file then cannot be read.
            write_audit(session, actor, f"file.opened.{kind}", "document", document_id)
        suffix = {"report": ".pdf", "source": ""}.get(kind, ".docx")
        data = await self._storage.get(key)
        if kind == "source":
            # Old Word files begin with their own signature.
            suffix = ".docx" if data.startswith(b"PK") else ".doc"
        return f"ish-{document_id}-{KINDS[kind]}{suffix}", data

    @staticmethod
    async def _key(
        repository: PanelRepository, document: Document, kind: str, item_id: int | None
    ) -> str | None:
        if kind == "source":
            return document.file_key
        if kind == "report":
            checks = await repository.checks(document.id)
            ready = [c.report_key for c in checks if c.status == CheckStatus.DONE]
            return ready[-1] if ready else None
        for fix in await repository.fixes(document_id=document.id):
            if fix.id == item_id and fix.status in (FixStatus.DONE, FixStatus.REVIEW):
                return fix.result_key if kind == "fixed" else fix.changes_key
        return None
