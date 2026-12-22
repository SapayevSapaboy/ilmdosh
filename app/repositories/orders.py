from datetime import datetime

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, Document, Fix, Notice, Order, Payment, User
from app.models.enums import FixStatus, NoticeKind, OrderStatus, PaymentStatus

WORKING = (FixStatus.QUEUED, FixStatus.RUNNING)
ACTIVE_FIX = (*WORKING, FixStatus.REVIEW)
FREE = "free"


class OrderRepository:
    """Whoever changes an order locks its row first, so changes of one order never overlap."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, entity: Order | Payment | Fix | Notice | AuditLog | Document) -> None:
        self._session.add(entity)
        await self._session.flush()

    async def delete(self, entity: Notice) -> None:
        await self._session.delete(entity)
        await self._session.flush()

    async def locked(self, order_id: int) -> Order | None:
        return await self._session.get(
            Order, order_id, with_for_update=True, populate_existing=True
        )

    async def locked_of_document(self, document_id: int) -> list[Order]:
        fixed = select(Fix.order_id).where(Fix.document_id == document_id)
        query = select(Order).where((Order.document_id == document_id) | Order.id.in_(fixed))
        return list(await self._session.scalars(query.order_by(Order.id).with_for_update()))

    async def get(self, order_id: int) -> Order | None:
        return await self._session.get(Order, order_id)

    async def user(self, user_id: int) -> User:
        return await self._session.get_one(User, user_id)

    async def document(self, document_id: int) -> Document | None:
        return await self._session.get(Document, document_id)

    async def open_order(self, document_id: int, tariff: str) -> Order | None:
        """An unpaid order of the same work."""
        query = select(Order).where(
            Order.document_id == document_id,
            Order.tariff == tariff,
            Order.status == OrderStatus.CREATED,
        )
        return await self._session.scalar(query.order_by(Order.id.desc()).limit(1))

    async def bought_documents(self, user_id: int) -> set[int]:
        query = select(Order.document_id).where(
            Order.user_id == user_id, Order.paid_at.is_not(None), Order.document_id.is_not(None)
        )
        return set(await self._session.scalars(query))

    async def free_is_used(self, document_id: int) -> bool:
        """Whether the owner of the work has had a free file, or this very work has failed."""
        owner = select(Document.user_id).where(Document.id == document_id).scalar_subquery()
        query = select(Order.id).where(
            Order.tariff == FREE,
            Order.user_id == owner,
            (Order.status != OrderStatus.CANCELLED) | (Order.document_id == document_id),
        )
        return await self._session.scalar(query.limit(1)) is not None

    async def opened_orders(self, user_id: int, limit: int) -> list[Order]:
        """Paid ones, and the free one unless it has failed."""
        free = (Order.tariff == FREE) & (Order.status != OrderStatus.CANCELLED)
        query = select(Order).where(Order.user_id == user_id, Order.paid_at.is_not(None) | free)
        return list(await self._session.scalars(query.order_by(Order.id.desc()).limit(limit)))

    async def outdated(self, status: OrderStatus, moment: datetime) -> list[int]:
        query = select(Order.id).where(Order.status == status, Order.expires_at <= moment)
        return list(await self._session.scalars(query))

    # Payments

    async def payment(self, provider: str, transaction_id: str) -> Payment | None:
        query = select(Payment).where(
            Payment.provider == provider, Payment.transaction_id == transaction_id
        )
        return await self._session.scalar(query.execution_options(populate_existing=True))

    async def payment_by_id(self, payment_id: int) -> Payment | None:
        return await self._session.get(Payment, payment_id, populate_existing=True)

    async def payments(self, order_id: int, *statuses: PaymentStatus) -> list[Payment]:
        query = select(Payment).where(Payment.order_id == order_id, Payment.status.in_(statuses))
        return list(await self._session.scalars(query.order_by(Payment.id)))

    async def statement(self, provider: str, start: int, end: int) -> list[Payment]:
        query = select(Payment).where(
            Payment.provider == provider, Payment.provider_time.between(start, end)
        )
        return list(await self._session.scalars(query.order_by(Payment.provider_time, Payment.id)))

    # Fixed files

    async def fix(self, fix_id: int) -> Fix | None:
        return await self._session.get(Fix, fix_id, populate_existing=True)

    async def active_fix(self, order_id: int) -> Fix | None:
        query = select(Fix).where(Fix.order_id == order_id, Fix.status.in_(ACTIVE_FIX))
        return await self._session.scalar(query)

    async def fixes_of_order(self, order_id: int) -> list[Fix]:
        query = select(Fix).where(Fix.order_id == order_id).order_by(Fix.id)
        return list(await self._session.scalars(query))

    async def fixes_of_document(self, document_id: int) -> list[Fix]:
        query = select(Fix).where(Fix.document_id == document_id).order_by(Fix.id)
        return list(await self._session.scalars(query))

    async def fixes_not_shown(self, limit: int) -> list[int]:
        unfinished = ("", *(status.value for status in ACTIVE_FIX))
        query = (
            select(Fix.id)
            .where(Fix.shown_status.in_(unfinished), Fix.status != Fix.shown_status)
            .order_by(Fix.id)
            .limit(limit)
        )
        return list(await self._session.scalars(query))

    async def fixes_queued_before(self, moment: datetime) -> list[int]:
        query = select(Fix.id).where(Fix.status == FixStatus.QUEUED, Fix.created_at < moment)
        return list(await self._session.scalars(query.order_by(Fix.id)))

    async def fixes_running_before(self, moment: datetime) -> list[int]:
        query = select(Fix.id).where(Fix.status == FixStatus.RUNNING, Fix.started_at < moment)
        return list(await self._session.scalars(query))

    # Notices

    async def unsent_notices(self, kinds: list[str], limit: int) -> list[int]:
        query = select(Notice.id).where(
            Notice.sent_at.is_(None),
            Notice.kind.in_(kinds),
            or_(Notice.send_after.is_(None), Notice.send_after <= func.now()),
        )
        return list(await self._session.scalars(query.order_by(Notice.id).limit(limit)))

    async def waiting_notice(self, kind: NoticeKind, payment_id: int) -> Notice | None:
        """A notice about the payment that still waits before it is sent."""
        query = select(Notice).where(
            Notice.kind == kind,
            Notice.payment_id == payment_id,
            Notice.sent_at.is_(None),
            Notice.send_after > func.now(),
        )
        return (await self._session.scalars(query)).first()

    async def refunded_fixes(self, order_id: int) -> list[Fix]:
        query = select(Fix).where(Fix.order_id == order_id, Fix.error == "refunded")
        return list(await self._session.scalars(query))

    async def drop_unsent(self, kind: NoticeKind, payment_id: int) -> None:
        query = delete(Notice).where(
            Notice.kind == kind, Notice.payment_id == payment_id, Notice.sent_at.is_(None)
        )
        await self._session.execute(query)

    async def notice(self, notice_id: int) -> Notice | None:
        return await self._session.get(Notice, notice_id)
