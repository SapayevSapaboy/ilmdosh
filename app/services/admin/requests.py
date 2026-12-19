"""Students ask to add the requirements of their university."""

from pathlib import PurePosixPath

from app.db import Sessions
from app.models import Notice, TemplateRequest, University
from app.models.enums import NoticeKind, RequestStatus
from app.repositories.panel import PAGE_SIZE, PanelRepository
from app.services.admin.templates import TemplatePanel
from app.services.audit import write_audit
from app.services.limits import utc_now
from app.services.refused import Refused
from app.storage import Storage

OPEN = (RequestStatus.NEW, RequestStatus.IN_PROGRESS)


class RequestPanel:
    def __init__(self, sessions: Sessions, storage: Storage, templates: TemplatePanel) -> None:
        self._sessions = sessions
        self._storage = storage
        self._templates = templates

    async def list(self, status: str, page: int) -> tuple[list[TemplateRequest], bool]:
        """status: one of RequestStatus, "open" or "all". Also tells whether there are more."""
        statuses = {"open": OPEN, "all": tuple(RequestStatus)}.get(status) or (
            RequestStatus(status),
        )
        async with self._sessions() as session:
            found = await PanelRepository(session).requests(statuses, page)
        return found[:PAGE_SIZE], len(found) > PAGE_SIZE

    async def get(self, request_id: int) -> tuple[TemplateRequest, University | None] | None:
        async with self._sessions() as session:
            request = await session.get(TemplateRequest, request_id)
            if request is None:
                return None
            university = None
            if request.university_id is not None:
                university = await session.get(University, request.university_id)
            return request, university

    async def start(self, request_id: int, actor: str) -> None:
        async with self._sessions.begin() as session:
            request = await self._locked(session, request_id)
            request.status = RequestStatus.IN_PROGRESS
            write_audit(session, actor, "request.started", "request", request_id)

    async def finish(self, request_id: int, university_id: int, actor: str) -> None:
        """The university is ready. The bot tells the student."""
        if university_id not in {u.id for u in await self._templates.usable()}:
            raise Refused("no_template")
        async with self._sessions.begin() as session:
            request = await self._locked(session, request_id)
            request.university_id = university_id
            self._close(session, request, RequestStatus.DONE, NoticeKind.REQUEST_DONE)
            write_audit(session, actor, "request.done", "request", request_id)

    async def reject(self, request_id: int, actor: str) -> None:
        async with self._sessions.begin() as session:
            request = await self._locked(session, request_id)
            self._close(session, request, RequestStatus.REJECTED, NoticeKind.REQUEST_REJECTED)
            write_audit(session, actor, "request.rejected", "request", request_id)

    async def document(self, request_id: int, actor: str) -> tuple[str, bytes]:
        """The name and the content of the requirement that the student has sent."""
        found = await self.get(request_id)
        if found is None or found[0].file_key is None:
            raise Refused("gone")
        key = found[0].file_key
        async with self._sessions.begin() as session:
            write_audit(session, actor, "request.document_opened", "request", request_id)
        return f"talab-{request_id}{PurePosixPath(key).suffix}", await self._storage.get(key)

    @staticmethod
    async def _locked(session, request_id: int) -> TemplateRequest:
        request = await session.get(TemplateRequest, request_id, with_for_update=True)
        if request is None or request.status not in OPEN:
            raise Refused("closed")
        return request

    @staticmethod
    def _close(session, request: TemplateRequest, status: RequestStatus, kind: NoticeKind) -> None:
        request.status, request.closed_at = status, utc_now()
        session.add(Notice(kind=kind, request_id=request.id))
