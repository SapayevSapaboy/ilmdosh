"""Changes of payments and orders, the same for every provider.

Every operation locks the order first and may be repeated: the second call changes nothing.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError

from app.db import Sessions
from app.logs import log_failure
from app.models import AuditLog, Fix, Notice, Order, Payment
from app.models.enums import FixStatus, NoticeKind, OrderStatus, PaymentStatus
from app.queue import WorkQueue
from app.repositories.orders import OrderRepository
from app.services.limits import utc_now
from app.services.order_status import change_status, undo_refund
from app.services.orders import PAYMENT_TIME
from app.tariffs import Tariffs

logger = logging.getLogger(__name__)

# The time in which the administrator can take back "the money is returned".
UNDO_TIME = timedelta(minutes=10)
# The reason that Payme uses for a transaction that nobody has finished in time.
REASON_TIMEOUT = 4
HELD = (PaymentStatus.PAID, PaymentStatus.REFUND_PENDING)


class PaymentRefused(Exception):
    """Codes: order_not_found, order_closed, already_paid, amount, busy, not_found, cancelled."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class PaymentView:
    id: int
    order_id: int
    transaction_id: str
    amount: int
    status: PaymentStatus
    provider_time: int | None
    created_at: datetime
    performed_at: datetime | None
    cancelled_at: datetime | None
    reason: int | None


def _view(payment: Payment) -> PaymentView:
    names = PaymentView.__dataclass_fields__
    return PaymentView(**{name: getattr(payment, name) for name in names})


class PaymentService:
    def __init__(self, sessions: Sessions, queue: WorkQueue, tariffs: Tariffs) -> None:
        self._sessions = sessions
        self._queue = queue
        self._tariffs = tariffs

    async def check(self, order_id: int, amount: int) -> None:
        """Raises PaymentRefused when the order cannot be paid with this amount in so'm."""
        async with self._sessions() as session:
            _ensure_payable(await OrderRepository(session).get(order_id), amount)

    async def begin(
        self,
        provider: str,
        transaction_id: str,
        order_id: int,
        amount: int,
        *,
        exclusive: bool,
        reference: str | None = None,
        provider_time: int | None = None,
    ) -> PaymentView:
        """Remember a transaction before the money is taken.

        exclusive: one unfinished transaction of the provider per order.
        """
        try:
            async with self._sessions.begin() as session:
                repository = OrderRepository(session)
                order = await repository.locked(order_id)
                if known := await repository.payment(provider, transaction_id):
                    if known.order_id != order_id:
                        raise PaymentRefused("order_not_found")
                    if known.amount != amount:
                        raise PaymentRefused("amount")
                    return _view(known)
                _ensure_payable(order, amount)
                for other in await repository.payments(order_id, PaymentStatus.PENDING):
                    if not exclusive or other.provider != provider:
                        continue
                    if not is_outdated(other):
                        raise PaymentRefused("busy")
                    other.status, other.reason = PaymentStatus.CANCELLED, REASON_TIMEOUT
                    other.cancelled_at = utc_now()
                payment = Payment(
                    order_id=order_id,
                    provider=provider,
                    transaction_id=transaction_id,
                    amount=amount,
                    status=PaymentStatus.PENDING,
                    reference=reference,
                    provider_time=provider_time,
                    created_at=utc_now(),
                )
                await repository.add(payment)
                return _view(payment)
        except IntegrityError:
            # The same transaction has just been used for another order.
            raise PaymentRefused("order_not_found") from None

    async def complete(
        self, provider: str, transaction_id: str, *, money_taken: bool
    ) -> tuple[PaymentView, bool]:
        """Open the order. Returns the payment and whether this call has changed it.

        money_taken: the provider cannot be refused any more. When the order cannot be opened,
        the payment is accepted and waits for a refund.
        """
        fix_id = None
        async with self._sessions.begin() as session:
            repository, payment, order = await _locked(session, provider, transaction_id)
            if payment.status in HELD:
                return _view(payment), False
            if payment.status != PaymentStatus.PENDING:
                raise PaymentRefused("cancelled")
            payment.performed_at = now = utc_now()
            opens = (
                order.paid_at is None
                and order.document_id is not None
                and order.status in (OrderStatus.CREATED, OrderStatus.EXPIRED)
            )
            if opens:
                tariff = self._tariffs.get(order.tariff)
                change_status(order, OrderStatus.PAID)
                order.paid_at, order.expires_at = now, now + timedelta(days=tariff.days)
                order.attempts_left = tariff.uploads
                payment.status = PaymentStatus.PAID
                fix = Fix(order_id=order.id, document_id=order.document_id, is_first=True)
                await repository.add(fix)
                fix_id = fix.id
            elif money_taken:
                payment.status = PaymentStatus.REFUND_PENDING
                # A second payment of an opened order does not close the order.
                if order.paid_at is None and order.status != OrderStatus.REFUND_PENDING:
                    change_status(order, OrderStatus.REFUND_PENDING)
                for kind in (NoticeKind.ADMIN_REFUND, NoticeKind.STUDENT_REFUND):
                    await repository.add(
                        Notice(kind=kind, order_id=order.id, payment_id=payment.id)
                    )
            else:
                raise PaymentRefused("order_closed")
            view = _view(payment)
        if fix_id is not None:
            try:
                await self._queue.enqueue_fix(fix_id)
            except Exception as exc:
                # The payment is saved, and the regular recovery puts the file into the queue.
                log_failure(logger, f"Queueing of fix {fix_id}", exc)
        return view, True

    async def cancel(
        self, provider: str, transaction_id: str, reason: int | None = None
    ) -> PaymentView:
        """The provider has cancelled the transaction or returned the money."""
        async with self._sessions.begin() as session:
            repository, payment, order = await _locked(session, provider, transaction_id)
            if payment.status == PaymentStatus.PENDING:
                payment.status = PaymentStatus.CANCELLED
                payment.cancelled_at, payment.reason = utc_now(), reason
            elif payment.status in HELD:
                payment.reason = reason
                await _refund(repository, payment, order)
                notice = Notice(kind=NoticeKind.ADMIN_REFUNDED, order_id=order.id)
                notice.payment_id = payment.id
                await repository.add(notice)
            return _view(payment)

    async def mark_refunded(self, payment_id: int, actor: str) -> bool:
        """The administrator has returned the money in the cabinet of the provider."""
        async with self._sessions.begin() as session:
            repository = OrderRepository(session)
            payment = await repository.payment_by_id(payment_id)
            if payment is None:
                return False
            order = await repository.locked(payment.order_id)
            payment = await repository.payment_by_id(payment_id)
            if payment.status != PaymentStatus.REFUND_PENDING:
                return False
            await _refund(repository, payment, order, delay=UNDO_TIME)
            await repository.add(
                AuditLog(
                    actor=actor,
                    action="payment.refunded",
                    object_type="payment",
                    object_id=str(payment_id),
                )
            )
            return True

    async def undo_refund(self, payment_id: int, actor: str) -> bool:
        """Take back "the money is returned" while the student has not been told."""
        async with self._sessions.begin() as session:
            repository = OrderRepository(session)
            payment = await repository.payment_by_id(payment_id)
            if payment is None:
                return False
            order = await repository.locked(payment.order_id)
            payment = await repository.payment_by_id(payment_id)
            notice = await repository.waiting_notice(NoticeKind.STUDENT_REFUNDED, payment_id)
            if payment.status != PaymentStatus.REFUNDED or notice is None:
                return False
            if await repository.refunded_fixes(order.id):
                return False  # A file that was being fixed has been stopped and cannot go on.
            await repository.delete(notice)
            payment.status, payment.cancelled_at = PaymentStatus.REFUND_PENDING, None
            if order.status == OrderStatus.REFUNDED:
                undo_refund(order)
            await repository.add(
                AuditLog(
                    actor=actor,
                    action="payment.refund_undone",
                    object_type="payment",
                    object_id=str(payment_id),
                )
            )
            return True

    async def find(self, provider: str, transaction_id: str) -> PaymentView | None:
        async with self._sessions() as session:
            payment = await OrderRepository(session).payment(provider, transaction_id)
            return _view(payment) if payment else None

    async def statement(self, provider: str, start: int, end: int) -> list[PaymentView]:
        async with self._sessions() as session:
            found = await OrderRepository(session).statement(provider, start, end)
            return [_view(payment) for payment in found]


def _ensure_payable(order: Order | None, amount: int) -> None:
    if order is None:
        raise PaymentRefused("order_not_found")
    if order.paid_at is not None:
        raise PaymentRefused("already_paid")
    offered = order.status == OrderStatus.CREATED and order.expires_at > utc_now()
    if not offered or order.document_id is None:
        raise PaymentRefused("order_closed")
    if order.price != amount:
        raise PaymentRefused("amount")


async def _locked(
    session, provider: str, transaction_id: str
) -> tuple[OrderRepository, Payment, Order]:
    repository = OrderRepository(session)
    payment = await repository.payment(provider, transaction_id)
    if payment is None:
        raise PaymentRefused("not_found")
    order = await repository.locked(payment.order_id)
    # Read again: it may have changed while the lock was awaited.
    payment = await repository.payment(provider, transaction_id)
    return repository, payment, order


async def _refund(
    repository: OrderRepository,
    payment: Payment,
    order: Order,
    delay: timedelta | None = None,
) -> None:
    payment.status, payment.cancelled_at = PaymentStatus.REFUNDED, utc_now()
    # The order stays open while another payment of it is kept.
    if not await repository.payments(order.id, *HELD):
        change_status(order, OrderStatus.REFUNDED)
        if fix := await repository.active_fix(order.id):
            fix.status, fix.error = FixStatus.FAILED, "refunded"
            fix.finished_at = utc_now()
    notice = Notice(kind=NoticeKind.STUDENT_REFUNDED, order_id=order.id, payment_id=payment.id)
    notice.send_after = utc_now() + delay if delay else None
    await repository.add(notice)


def is_outdated(payment: Payment | PaymentView) -> bool:
    return utc_now() - payment.created_at > PAYMENT_TIME
