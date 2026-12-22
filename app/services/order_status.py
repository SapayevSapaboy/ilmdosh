"""Which changes of the status of an order are allowed."""

from app.models import Order
from app.models.enums import OrderStatus

S = OrderStatus
TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    S.CREATED: {S.PAID, S.EXPIRED, S.CANCELLED, S.REFUND_PENDING},
    # Money may arrive after the offer has ended.
    S.EXPIRED: {S.PAID, S.REFUND_PENDING, S.REFUNDED},
    S.CANCELLED: {S.REFUND_PENDING},
    # A free file that could not be fixed is cancelled: the student keeps the chance.
    S.PAID: {S.DELIVERED, S.CANCELLED, S.REFUND_PENDING, S.REFUNDED},
    S.DELIVERED: {S.EXPIRED, S.REFUND_PENDING, S.REFUNDED},
    S.REFUND_PENDING: {S.REFUNDED},  # reopen() is the only way back.
    S.REFUNDED: set(),
}


class TransitionError(Exception):
    """The status of an order cannot change this way."""


def change_status(order: Order, status: OrderStatus) -> None:
    if status not in TRANSITIONS[OrderStatus(order.status)]:
        raise TransitionError(f"{order.status} -> {status}")
    if status == S.PAID and order.paid_at is not None:
        raise TransitionError("the order has been paid already")
    order.status = status
    if status in (S.EXPIRED, S.CANCELLED, S.REFUNDED):
        order.fingerprint = None  # It is not needed any more.


def undo_refund(order: Order) -> None:
    """The administrator marked the money as returned by mistake.

    Only an order that waited for its money is closed by that mark, so it waits again.
    """
    if order.status != S.REFUNDED:
        raise TransitionError(f"{order.status} was not refunded")
    order.status = S.REFUND_PENDING


def reopen(order: Order) -> None:
    """The file that was paid for is tried again, so the money is not returned yet."""
    if order.status != S.REFUND_PENDING or order.paid_at is None:
        raise TransitionError(f"{order.status} cannot be opened again")
    order.status = S.PAID
