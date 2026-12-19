"""Messages about orders that must reach the administrator or the student."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Sessions
from app.models import (
    Check,
    Complaint,
    Document,
    FileAccess,
    Notice,
    TemplateRequest,
    University,
    User,
)
from app.models.enums import NoticeKind
from app.repositories.orders import OrderRepository
from app.services.limits import utc_now

TO_ADMIN = (
    NoticeKind.ADMIN_REFUND,
    NoticeKind.ADMIN_REVIEW,
    NoticeKind.ADMIN_REFUNDED,
    NoticeKind.ADMIN_COMPLAINT,
)
TO_STUDENT = (
    NoticeKind.STUDENT_REFUND,
    NoticeKind.STUDENT_REFUNDED,
    NoticeKind.REQUEST_DONE,
    NoticeKind.REQUEST_REJECTED,
    NoticeKind.FILE_ACCESS,
)


@dataclass(frozen=True)
class NoticeView:
    id: int
    kind: NoticeKind
    telegram_id: int
    lang: str
    order_id: int | None = None
    payment_id: int | None = None
    amount: int | None = None
    provider: str | None = None
    # The number to look for in the cabinet of the provider.
    reference: str | None = None
    fix_id: int | None = None
    similarity: float | None = None
    request_id: int | None = None
    # The name of the university in a request, or the one that was added.
    university: str | None = None
    access_id: int | None = None
    reason: str | None = None
    work_date: datetime | None = None
    # The number of the work in the panel.
    document_id: int | None = None


class NoticeService:
    def __init__(self, sessions: Sessions) -> None:
        self._sessions = sessions

    async def unsent(self, with_admin: bool) -> list[int]:
        """Notices to the administrator wait until the administrator is known."""
        kinds = [*TO_STUDENT, *(TO_ADMIN if with_admin else ())]
        async with self._sessions() as session:
            return await OrderRepository(session).unsent_notices([k.value for k in kinds], 50)

    async def view(self, notice_id: int) -> NoticeView | None:
        async with self._sessions() as session:
            repository = OrderRepository(session)
            notice = await repository.notice(notice_id)
            if notice is None:
                return None
            if notice.access_id is not None:
                return await self._about_access(session, notice)
            if notice.request_id is not None:
                return await self._about_request(session, notice)
            if notice.complaint_id is not None:
                return await self._about_complaint(session, notice)
            order = await repository.get(notice.order_id)
            user = await repository.user(order.user_id)
            payment = fix = None
            if notice.payment_id is not None:
                payment = await repository.payment_by_id(notice.payment_id)
            if notice.fix_id is not None:
                fix = await repository.fix(notice.fix_id)
            return NoticeView(
                id=notice.id,
                kind=notice.kind,
                telegram_id=user.telegram_id,
                lang=user.lang,
                order_id=order.id,
                payment_id=notice.payment_id,
                amount=payment.amount if payment else None,
                provider=payment.provider if payment else None,
                reference=(payment.reference or payment.transaction_id) if payment else None,
                fix_id=notice.fix_id,
                similarity=fix.similarity if fix else None,
            )

    @staticmethod
    async def _about_request(session: AsyncSession, notice: Notice) -> NoticeView:
        request = await session.get_one(TemplateRequest, notice.request_id)
        user = await session.get_one(User, request.user_id)
        name = request.university_name
        if request.university_id is not None:
            name = (await session.get_one(University, request.university_id)).name
        return NoticeView(
            id=notice.id,
            kind=notice.kind,
            telegram_id=user.telegram_id,
            lang=user.lang,
            request_id=request.id,
            university=name,
        )

    @staticmethod
    async def _about_access(session: AsyncSession, notice: Notice) -> NoticeView:
        access = await session.get_one(FileAccess, notice.access_id)
        document = await session.get_one(Document, access.document_id)
        user = await session.get_one(User, document.user_id)
        return NoticeView(
            id=notice.id,
            kind=notice.kind,
            telegram_id=user.telegram_id,
            lang=user.lang,
            access_id=access.id,
            reason=access.reason,
            work_date=document.created_at,
        )

    @staticmethod
    async def _about_complaint(session: AsyncSession, notice: Notice) -> NoticeView:
        """The words of the student are only in the panel."""
        complaint = await session.get_one(Complaint, notice.complaint_id)
        check = await session.get_one(Check, complaint.check_id)
        document = await session.get_one(Document, check.document_id)
        user = await session.get_one(User, document.user_id)
        return NoticeView(
            id=notice.id,
            kind=notice.kind,
            telegram_id=user.telegram_id,
            lang=user.lang,
            document_id=document.id,
        )

    async def mark_sent(self, notice_id: int) -> None:
        async with self._sessions.begin() as session:
            if notice := await OrderRepository(session).notice(notice_id):
                notice.sent_at = utc_now()
