"""Queries of the administrator's panel."""

from collections.abc import Collection
from datetime import date, datetime
from typing import Any

from sqlalchemy import Date as DateType
from sqlalchemy import RowMapping, and_, cast, exists, false, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AICall,
    AuditLog,
    Check,
    Complaint,
    DailyChecks,
    Document,
    FileAccess,
    Fix,
    Notice,
    Order,
    Payment,
    Plan,
    Template,
    TemplateRequest,
    TemplateTrial,
    University,
    User,
)
from app.models.enums import (
    CheckStatus,
    FixStatus,
    NoticeKind,
    OrderStatus,
    PaymentStatus,
    RequestStatus,
    TemplateStatus,
)

PAGE_SIZE = 30
MAX_INTEGER = 2**31 - 1
MAX_BIGINT = 2**63 - 1
# Any number: it only has to be the same for everybody who adds a university.
UNIVERSITIES_LOCK = 8001

CHECK_TIME = func.coalesce(Check.finished_at, Check.started_at, Check.created_at)
FIX_TIME = func.coalesce(Fix.finished_at, Fix.started_at, Fix.created_at)


def _day(moment):
    return cast(func.timezone("Asia/Tashkent", moment), DateType)


class PanelRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _all(self, query) -> list[Any]:
        return list(await self._session.scalars(query))

    async def _rows(self, query) -> list[RowMapping]:
        return list((await self._session.execute(query)).mappings())

    # Universities and templates

    async def lock_universities(self) -> None:
        """Until the end of the transaction."""
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": UNIVERSITIES_LOCK}
        )

    async def universities(self) -> list[University]:
        return await self._all(select(University).order_by(University.name))

    async def universities_with(self, statuses: list[TemplateStatus]) -> list[University]:
        usable = exists().where(
            Template.university_id == University.id, Template.status.in_(statuses)
        )
        query = select(University).where(University.is_active, usable)
        return await self._all(query.order_by(University.name))

    async def templates(self) -> list[Template]:
        return await self._all(
            select(Template).order_by(
                Template.faculty.nulls_first(), Template.lang, Template.version
            )
        )

    async def locked_template(self, template_id: int) -> Template | None:
        return await self._session.get(Template, template_id, with_for_update=True)

    async def versions(self, template: Template) -> list[Template]:
        query = select(Template).where(
            Template.university_id.is_not_distinct_from(template.university_id),
            Template.faculty.is_not_distinct_from(template.faculty),
            Template.lang == template.lang,
        )
        return await self._all(query.order_by(Template.version.desc()))

    async def trials(self, template_id: int) -> list[TemplateTrial]:
        query = select(TemplateTrial).where(TemplateTrial.template_id == template_id)
        return await self._all(query.order_by(TemplateTrial.id.desc()).limit(5))

    # Requests

    async def requests(
        self, statuses: Collection[RequestStatus], page: int
    ) -> list[TemplateRequest]:
        query = select(TemplateRequest).where(TemplateRequest.status.in_(statuses))
        return await self._all(_page(query.order_by(TemplateRequest.id.desc()), page))

    # Orders. Lists hold one more row than a page when there is a next one.

    async def orders(
        self,
        text: str,
        status: OrderStatus | None,
        refunds: bool,
        reviews: bool,
        provider: str,
        start: datetime | None,
        end: datetime | None,
        page: int,
    ) -> list[tuple[Order, int]]:
        query = select(Order, User.telegram_id).join(User, User.id == Order.user_id)
        payment = [Payment.order_id == Order.id]
        if text:
            same = [
                exists().where(
                    Payment.order_id == Order.id,
                    or_(Payment.transaction_id == text, Payment.reference == text),
                )
            ]
            if text.isascii() and text.isdigit():
                number = int(text)
                same += [Order.id == number] if number <= MAX_INTEGER else []
                same += [User.telegram_id == number] if number <= MAX_BIGINT else []
            query = query.where(or_(*same))
        if status is not None:
            query = query.where(Order.status == status)
        if refunds:
            payment.append(Payment.status == PaymentStatus.REFUND_PENDING)
        if reviews:
            query = query.where(
                exists().where(Fix.order_id == Order.id, Fix.status == FixStatus.REVIEW)
            )
        if provider:
            payment.append(Payment.provider == provider)
        if len(payment) > 1:
            query = query.where(exists().where(and_(*payment)))
        if start is not None:
            query = query.where(Order.created_at >= start)
        if end is not None:
            query = query.where(Order.created_at < end)
        found = await self._session.execute(_page(query.order_by(Order.id.desc()), page))
        return [tuple(row) for row in found]

    async def order(self, order_id: int) -> tuple[Order, int] | None:
        query = select(Order, User.telegram_id).join(User, User.id == Order.user_id)
        row = (await self._session.execute(query.where(Order.id == order_id))).one_or_none()
        return tuple(row) if row else None

    async def undoable_refunds(self, order_id: int) -> set[int]:
        """Payments whose notice of the returned money still waits."""
        query = select(Notice.payment_id).where(
            Notice.order_id == order_id,
            Notice.kind == NoticeKind.STUDENT_REFUNDED,
            Notice.sent_at.is_(None),
            Notice.send_after > func.now(),
        )
        return set(await self._session.scalars(query)) - {None}

    async def payments(self, order_ids: list[int]) -> list[Payment]:
        query = select(Payment).where(Payment.order_id.in_(order_ids))
        return await self._all(query.order_by(Payment.id))

    async def fixes(self, order_id: int | None = None, document_id: int | None = None) -> list[Fix]:
        query = select(Fix).order_by(Fix.id)
        if order_id is not None:
            query = query.where(Fix.order_id == order_id)
        if document_id is not None:
            query = query.where(Fix.document_id == document_id)
        return await self._all(query)

    # Errors

    async def failed_checks(
        self, codes: Collection[str] | None, stuck: datetime | None, limit: int
    ) -> list[Check]:
        query = select(Check)
        if stuck is not None:
            active = (CheckStatus.QUEUED, CheckStatus.RUNNING)
            query = query.where(Check.status.in_(active), CHECK_TIME < stuck)
        else:
            query = query.where(Check.status == CheckStatus.FAILED)
        if codes is not None:
            query = query.where(Check.error.in_(codes))
        return await self._all(query.order_by(CHECK_TIME.desc()).limit(limit))

    async def failed_fixes(
        self,
        codes: Collection[str] | None,
        ignored: Collection[str],
        stuck: datetime | None,
        limit: int,
    ) -> list[tuple[Fix, Order]]:
        query = select(Fix, Order).join(Order, Order.id == Fix.order_id)
        if stuck is not None:
            active = (FixStatus.QUEUED, FixStatus.RUNNING)
            query = query.where(Fix.status.in_(active), FIX_TIME < stuck)
        else:
            query = query.where(Fix.status == FixStatus.FAILED, Fix.error.not_in(ignored))
        if codes is not None:
            query = query.where(Fix.error.in_(codes))
        found = await self._session.execute(query.order_by(FIX_TIME.desc()).limit(limit))
        return [tuple(row) for row in found]

    # Works

    async def documents(
        self,
        text: str,
        status: CheckStatus | None,
        start: datetime | None,
        end: datetime | None,
        page: int,
    ) -> list[RowMapping]:
        """Works with the result of their last check and whether a fix was made."""
        last = (
            select(Check.document_id, func.max(Check.id).label("check_id"))
            .group_by(Check.document_id)
            .subquery()
        )
        fixed = exists().where(Fix.document_id == Document.id, Fix.status == FixStatus.DONE)
        query = (
            select(
                Document.id,
                Document.created_at,
                User.telegram_id,
                Check.status,
                Check.issues_count,
                Check.page_count,
                fixed.label("fixed"),
            )
            .join(User, User.id == Document.user_id)
            .outerjoin(last, last.c.document_id == Document.id)
            .outerjoin(Check, Check.id == last.c.check_id)
        )
        if text:
            number = int(text) if text.isascii() and text.isdigit() else None
            same = []
            same += [Document.id == number] if number is not None and number <= MAX_INTEGER else []
            same += (
                [User.telegram_id == number] if number is not None and number <= MAX_BIGINT else []
            )
            query = query.where(or_(*same) if same else false())
        if status is not None:
            query = query.where(Check.status == status)
        if start is not None:
            query = query.where(Document.created_at >= start)
        if end is not None:
            query = query.where(Document.created_at < end)
        return await self._rows(_page(query.order_by(Document.id.desc()), page))

    async def users(self, text: str, state: str, page: int) -> list[User]:
        """Newest first. The text is a Telegram number or a part of the nickname."""
        query = select(User)
        if text:
            number = int(text) if text.isascii() and text.isdigit() else None
            nick = text.lstrip("@").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            same = [User.username.ilike(f"%{nick}%", escape="\\")] if nick else []
            if number is not None and number <= MAX_BIGINT:
                same.append(User.telegram_id == number)
            query = query.where(or_(*same) if same else false())
        if state == "active":
            query = query.where(User.left_at.is_(None))
        elif state == "left":
            query = query.where(User.left_at.is_not(None))
        return await self._all(_page(query.order_by(User.id.desc()), page))

    async def user_counts(self) -> RowMapping:
        query = select(
            func.count().label("total"),
            func.count().filter(User.left_at.is_(None)).label("active"),
            func.count().filter(User.left_at.is_not(None)).label("left"),
        )
        return (await self._session.execute(query)).mappings().one()

    async def activity(self, start: datetime, end: datetime) -> RowMapping:
        """Users who came, used the bot or stopped it, and plans that were begun."""
        query = select(
            func.count().filter(User.created_at >= start, User.created_at < end).label("joined"),
            func.count().filter(User.seen_at >= start, User.seen_at < end).label("active"),
            func.count().filter(User.left_at >= start, User.left_at < end).label("left"),
        )
        users = (await self._session.execute(query)).mappings().one()
        plans = select(func.count()).where(Plan.created_at >= start, Plan.created_at < end)
        return {**users, "plans": await self._session.scalar(plans)}

    async def document(self, document_id: int) -> tuple[Document, str | None] | None:
        """The work and the name of its university."""
        query = (
            select(Document, University.name)
            .join(Template, Template.id == Document.template_id)
            .outerjoin(University, University.id == Template.university_id)
            .where(Document.id == document_id)
        )
        row = (await self._session.execute(query)).one_or_none()
        return tuple(row) if row else None

    async def checks(self, document_id: int) -> list[Check]:
        query = select(Check).where(Check.document_id == document_id)
        return await self._all(query.order_by(Check.id))

    async def access(self, document_id: int) -> list[FileAccess]:
        query = select(FileAccess).where(FileAccess.document_id == document_id)
        return await self._all(query.order_by(FileAccess.id.desc()))

    async def audit(self, page: int) -> list[AuditLog]:
        return await self._all(_page(select(AuditLog).order_by(AuditLog.id.desc()), page))

    async def complaint_rows(self, document_id: int | None = None) -> list[tuple[Complaint, int]]:
        """With the number of the work, the newest first."""
        query = select(Complaint, Check.document_id).join(Check, Check.id == Complaint.check_id)
        if document_id is not None:
            query = query.where(Check.document_id == document_id)
        found = await self._session.execute(query.order_by(Complaint.id.desc()).limit(100))
        return [tuple(row) for row in found]

    async def todo(self, codes: Collection[str], since: datetime) -> tuple[int, int, int, int, int]:
        """New requests, refunds and reviews that wait, errors since the moment, complaints."""

        def count(model, *conditions):
            return select(func.count()).select_from(model).where(*conditions).scalar_subquery()

        checks = count(Check, Check.error.in_(codes), Check.finished_at >= since)
        fixes = count(Fix, Fix.error.in_(codes), Fix.finished_at >= since)
        query = select(
            count(TemplateRequest, TemplateRequest.status == RequestStatus.NEW),
            count(Payment, Payment.status == PaymentStatus.REFUND_PENDING),
            count(Fix, Fix.status == FixStatus.REVIEW),
            checks + fixes,
            count(Complaint),
        )
        return tuple((await self._session.execute(query)).one())

    # Statistics. Every row has a day in Tashkent.

    async def checks_by_day(self, first: date) -> list[RowMapping]:
        done = func.sum(DailyChecks.done).label("done")
        failed = func.sum(DailyChecks.failed).label("failed")
        query = select(DailyChecks.day, done, failed).where(DailyChecks.day >= first)
        return await self._rows(query.group_by(DailyChecks.day))

    async def orders_by_day(self, start: datetime) -> list[RowMapping]:
        day = _day(Order.paid_at).label("day")
        query = select(day, func.count().label("orders")).where(Order.paid_at >= start)
        return await self._rows(query.group_by(day))

    async def money_by_day(
        self, start: datetime, statuses: Collection[PaymentStatus]
    ) -> list[RowMapping]:
        """Received money by the day of the payment, returned money by the day of the return."""
        rows = []
        for moment, name, kept in (
            (Payment.performed_at, "revenue", statuses),
            (Payment.cancelled_at, "refunds", (PaymentStatus.REFUNDED,)),
        ):
            day = _day(moment).label("day")
            query = select(day, func.sum(Payment.amount).label(name))
            query = query.where(moment >= start, Payment.status.in_(kept))
            rows += await self._rows(query.group_by(day))
        return rows

    async def ai_cost_by_day(self, start: datetime) -> list[RowMapping]:
        day = _day(AICall.created_at).label("day")
        query = select(day, func.sum(AICall.cost_usd).label("ai_cost"))
        return await self._rows(query.where(AICall.created_at >= start).group_by(day))


def _page(query, page: int):
    return query.offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE + 1)
