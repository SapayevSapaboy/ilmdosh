"""Checks as the student sees them: send, follow, repeat, delete, rate."""

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.db import Sessions
from app.logs import log_failure
from app.models import Check, Complaint, Document, Notice
from app.models import Issue as IssueRow
from app.models.enums import CheckStatus, FixStatus, NoticeKind, OrderStatus
from app.queue import WorkQueue
from app.repositories.checks import ACTIVE, CheckRepository
from app.repositories.orders import WORKING, OrderRepository
from app.repositories.templates import TemplateRepository
from app.repositories.users import UserRepository
from app.services.audit import write_audit
from app.services.catalog import source_of
from app.services.limits import DailyLimit, utc_now
from app.services.names import clean_name
from app.services.order_status import change_status
from app.services.refused import Refused
from app.services.reports import SHOWN_PLACES, TemplateSource
from app.storage import Storage
from docengine.issues import Issue, Location, Severity

logger = logging.getLogger(__name__)

KEEP_DAYS = 14
WORKS_SHOWN = 10
# The same file may pass next time. Other errors need another file.
RETRYABLE = {"timeout", "internal", "render_failed", "doc_failed"}
# The student may insist that this is a dissertation.
NOT_A_THESIS = "not_a_thesis"
REPEATABLE = RETRYABLE | {NOT_A_THESIS}
MAX_COMMENT = 1000


class CheckRefused(Exception):
    """Not possible now. The code is "active", "limit" or "fixing"."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class CheckView:
    id: int
    document_id: int
    telegram_id: int
    lang: str
    status: CheckStatus
    error: str | None
    message_id: int | None
    issues_count: int
    page_count: int | None
    converted: bool
    report_key: str | None
    source: TemplateSource
    created_at: datetime
    delete_at: datetime
    file_name: str | None = None
    issues: list[Issue] = field(default_factory=list)

    @property
    def retryable(self) -> bool:
        return self.status == CheckStatus.FAILED and self.error in RETRYABLE

    @property
    def doubtful(self) -> bool:
        return self.status == CheckStatus.FAILED and self.error == NOT_A_THESIS


@dataclass(frozen=True)
class Deleted:
    # Progress messages of checks that will never finish.
    message_ids: list[int]


class CheckService:
    def __init__(
        self, sessions: Sessions, storage: Storage, queue: WorkQueue, limit: DailyLimit
    ) -> None:
        self._sessions = sessions
        self._storage = storage
        self._queue = queue
        self._limit = limit

    async def ensure_allowed(self, user_id: int) -> None:
        """Raises CheckRefused. Called before the file is downloaded."""
        async with self._sessions() as session:
            if await CheckRepository(session).has_active(user_id):
                raise CheckRefused("active")
        if not await self._limit.left(user_id):
            raise CheckRefused("limit")

    async def submit(
        self,
        user_id: int,
        template_id: int,
        message_id: int,
        data: bytes,
        name: str | None = None,
    ) -> int:
        await self.ensure_allowed(user_id)
        key = f"documents/{uuid.uuid4().hex}/source"
        if not await self._limit.take(user_id, key):
            raise CheckRefused("limit")
        document = Document(
            user_id=user_id,
            template_id=template_id,
            file_key=key,
            file_name=clean_name(name),
            delete_at=utc_now() + timedelta(days=KEEP_DAYS),
        )
        try:
            # The row comes first: a file without a row would never be deleted.
            async with self._sessions.begin() as session:
                repository = CheckRepository(session)
                await repository.add(document)
                check = Check(document_id=document.id, message_id=message_id)
                await repository.add(check)
        except BaseException:
            await self._limit.give_back(user_id, key)
            raise
        try:
            await self._storage.put(key, data)
            await self._queue.enqueue(check.id)
        except BaseException:
            # Also gives the free check back.
            await self.delete(document.id)
            raise
        return check.id

    async def retry(self, check_id: int, user_id: int, message_id: int) -> bool:
        """Repeat a failed check of the same file. False when there is nothing to repeat."""
        await self.ensure_allowed(user_id)
        async with self._sessions.begin() as session:
            row = await CheckRepository(session).locked(check_id)
            if row is None or row[1].user_id != user_id:
                return False
            check, document = row
            if check.status != CheckStatus.FAILED or check.error not in REPEATABLE:
                return False
            if not await self._limit.take(user_id, document.file_key):
                raise CheckRefused("limit")
            _put_back(check)
            check.message_id = message_id
        await self._queue.enqueue(check_id)
        return True

    async def restart(self, check_id: int, actor: str) -> None:
        """The administrator repeats a failed check. It is not counted in the daily limit."""
        async with self._sessions.begin() as session:
            row = await CheckRepository(session).locked(check_id)
            if row is None or row[0].status != CheckStatus.FAILED:
                raise Refused("not_failed")
            _put_back(row[0])
            write_audit(session, actor, "check.restarted", "check", check_id)
        await self._queue.enqueue(check_id)

    async def view(self, check_id: int, user_id: int | None = None) -> CheckView | None:
        """With user_id given, only a check of that user is found."""
        async with self._sessions() as session:
            repository = CheckRepository(session)
            row = await repository.view(check_id)
            if row is None or user_id not in (None, row[1].user_id):
                return None
            check, document, user, template = row
            return CheckView(
                id=check.id,
                document_id=document.id,
                telegram_id=user.telegram_id,
                lang=user.lang,
                status=check.status,
                error=check.error,
                message_id=check.message_id,
                issues_count=check.issues_count,
                page_count=check.page_count,
                converted=check.converted,
                report_key=check.report_key,
                source=await source_of(template, TemplateRepository(session)),
                created_at=check.created_at,
                delete_at=document.delete_at,
                file_name=document.file_name,
                issues=[from_row(issue) for issue in await repository.issues(check_id)],
            )

    async def works(self, user_id: int) -> list[CheckView]:
        async with self._sessions() as session:
            ids = await CheckRepository(session).latest_of_user(user_id, WORKS_SHOWN)
        views = [await self.view(check_id) for check_id in ids]
        return [view for view in views if view]

    async def report(self, view: CheckView) -> bytes:
        return await self._storage.get(view.report_key)

    async def delete(self, document_id: int, user_id: int | None = None) -> Deleted | None:
        """Delete the files, then every record of the work. None when there is no such work.

        Raises CheckRefused while a paid file is being fixed.
        """
        async with self._sessions.begin() as session:
            repository, orders = CheckRepository(session), OrderRepository(session)
            # Orders are locked before documents, as when a payment arrives.
            related = await orders.locked_of_document(document_id)
            document = await repository.locked_document(document_id)
            if document is None or user_id not in (None, document.user_id):
                return None
            fixes = await orders.fixes_of_document(document_id)
            if any(fix.status in WORKING for fix in fixes):
                raise CheckRefused("fixing")
            checks = await repository.checks_of(document_id)
            files = [document.file_key, *(check.report_key for check in checks)]
            for fix in fixes:
                files += [fix.result_key, fix.changes_key]
            await self._storage.delete(*filter(None, files))
            for order in related:
                if order.status == OrderStatus.CREATED:
                    change_status(order, OrderStatus.CANCELLED)
                elif order.status == OrderStatus.PAID:
                    # The fixed file was ready, but has not been sent yet.
                    change_status(order, OrderStatus.DELIVERED)
                reviewed = [
                    f for f in fixes if f.order_id == order.id and f.status == FixStatus.REVIEW
                ]
                order.attempts_left += len(reviewed)
            active = [check for check in checks if check.status in ACTIVE]
            await repository.remove(document)
        if active:
            await self._limit.give_back(document.user_id, document.file_key)
        return Deleted([check.message_id for check in active if check.message_id])

    async def purge(self) -> int:
        """Delete everything that is older than promised. Returns the number of documents."""
        async with self._sessions() as session:
            expired = await CheckRepository(session).expired_documents(utc_now(), 500)
        count = 0
        for document_id in expired:
            try:
                await self.delete(document_id)
                count += 1
            except CheckRefused:
                pass  # It is being fixed now and is deleted the next time.
            except Exception as exc:  # The others must not wait for this one.
                log_failure(logger, f"Deletion of document {document_id}", exc)
        return count

    async def not_shown(self) -> list[int]:
        async with self._sessions() as session:
            return await CheckRepository(session).not_shown(50)

    async def mark_shown(self, check_id: int, status: CheckStatus) -> None:
        async with self._sessions.begin() as session:
            row = await CheckRepository(session).locked(check_id)
            if row and row[0].status == status:
                row[0].shown_status = status.value

    async def answer(self, check_id: int, user_id: int, **values) -> bool:
        """Save an answer under the report: useful=..., or would_buy=... with price=..."""
        async with self._sessions.begin() as session:
            row = await CheckRepository(session).locked(check_id)
            if row is None or row[1].user_id != user_id:
                return False
            await UserRepository(session).save_feedback(user_id, check_id, **values)
            return True

    async def complain(self, check_id: int, user_id: int, comment: str | None) -> bool:
        """Tell the administrator that the result is wrong. False: told already, or no such work."""
        async with self._sessions.begin() as session:
            repository = CheckRepository(session)
            row = await repository.locked(check_id)
            if row is None or row[1].user_id != user_id or await repository.complaint(check_id):
                return False
            complaint = Complaint(check_id=check_id, comment=comment and comment[:MAX_COMMENT])
            await repository.add(complaint)
            session.add(Notice(kind=NoticeKind.ADMIN_COMPLAINT, complaint_id=complaint.id))
            return True


def _put_back(check: Check) -> None:
    # Whoever repeats such a check has seen the question and wants the report.
    check.confirmed = check.confirmed or check.error == NOT_A_THESIS
    check.status, check.shown_status = CheckStatus.QUEUED, CheckStatus.QUEUED.value
    check.error = check.error_detail = check.started_at = check.finished_at = None


def to_row(issue: Issue) -> IssueRow:
    """Excerpts are left out: the database never holds words of a dissertation."""
    places = [[p.page, p.section, p.heading] for p in issue.locations[:SHOWN_PLACES]]
    return IssueRow(
        type=issue.type,
        severity=issue.severity.value,
        count=issue.count,
        location=json.dumps(places, separators=(",", ":")),
        message_key=issue.message_key,
        params=issue.params,
        auto_fixable=issue.auto_fixable,
    )


def from_row(row: IssueRow) -> Issue:
    places = json.loads(row.location or "[]")
    return Issue(
        type=row.type,
        severity=Severity(row.severity),
        message_key=row.message_key,
        params=row.params,
        auto_fixable=row.auto_fixable,
        count=row.count,
        locations=[Location(page, section, heading) for page, section, heading in places],
    )
