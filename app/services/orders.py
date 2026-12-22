"""Orders: what is sold and for how long."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError

from app.db import Sessions
from app.models import Fix, Order
from app.models.enums import CheckStatus, OrderStatus, PaymentStatus
from app.repositories.checks import CheckRepository
from app.repositories.orders import FREE, OrderRepository
from app.services.checks import CheckView
from app.services.limits import utc_now
from app.services.order_status import change_status
from app.tariffs import Tariff, Tariffs
from docengine.issues import Severity

FIX = "fix"
# How long an offer is valid when it is not paid.
OFFER_TIME = timedelta(hours=24)
# Payme cancels its transactions after this time.
PAYMENT_TIME = timedelta(hours=12)
ORDERS_SHOWN = 5


class OrderRefused(Exception):
    """The code is "gone", "bought", "nothing" or "free_used"."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class OrderView:
    id: int
    price: int
    status: OrderStatus
    attempts_left: int
    expires_at: datetime | None
    is_free: bool = False

    @property
    def has_uploads(self) -> bool:
        return (
            self.attempts_left > 0 and self.expires_at is not None and self.expires_at > utc_now()
        )

    @property
    def accepts_files(self) -> bool:
        return self.status == OrderStatus.DELIVERED and self.has_uploads


def order_view(order: Order) -> OrderView:
    return OrderView(
        order.id,
        order.price,
        order.status,
        order.attempts_left,
        order.expires_at,
        order.tariff == FREE,
    )


def fixable(view: CheckView) -> tuple[int, int]:
    """How many problems the program fixes, and how many are left to the student."""
    shown = [issue for issue in view.issues if issue.severity != Severity.INFO]
    automatic = sum(issue.auto_fixable for issue in shown)
    return automatic, len(shown) - automatic


class OrderService:
    def __init__(self, sessions: Sessions, tariffs: Tariffs) -> None:
        self._sessions = sessions
        self._tariffs = tariffs

    @property
    def tariff(self) -> Tariff:
        return self._tariffs.fix

    def offered(self, view: CheckView) -> bool:
        """A fixed file is sold only when there is something to fix."""
        return self._tariffs.fix.enabled and self._has_work(view)

    @staticmethod
    def _has_work(view: CheckView) -> bool:
        return view.status == CheckStatus.DONE and fixable(view)[0] > 0

    async def free_offered(self, view: CheckView) -> bool:
        """Whether the student may still have this work fixed for nothing."""
        if not self._tariffs.free_fix.enabled or not self._has_work(view):
            return False
        async with self._sessions() as session:
            return not await OrderRepository(session).free_is_used(view.document_id)

    async def open_free(self, view: CheckView, user_id: int, message_id: int) -> int:
        """Open the free order and return the file to be fixed. Raises OrderRefused."""
        if not self._tariffs.free_fix.enabled or not self._has_work(view):
            raise OrderRefused("nothing")
        try:
            async with self._sessions.begin() as session:
                repository = OrderRepository(session)
                document = await CheckRepository(session).locked_document(view.document_id)
                if document is None or document.user_id != user_id:
                    raise OrderRefused("gone")
                if await repository.free_is_used(document.id):
                    raise OrderRefused("free_used")
                order = Order(
                    user_id=user_id,
                    document_id=document.id,
                    template_id=document.template_id,
                    tariff=FREE,
                    price=0,
                    expires_at=document.delete_at,
                    status=OrderStatus.PAID,
                    attempts_left=0,
                )
                await repository.add(order)
                fix = Fix(
                    order_id=order.id,
                    document_id=document.id,
                    is_first=True,
                    message_id=message_id,
                )
                await repository.add(fix)
                return fix.id
        except IntegrityError:
            # Another work of the student has just been sent for the same chance.
            raise OrderRefused("free_used") from None

    async def bought(self, user_id: int) -> set[int]:
        """Ids of the documents that are paid for already."""
        async with self._sessions() as session:
            return await OrderRepository(session).bought_documents(user_id)

    async def create(self, view: CheckView, user_id: int) -> OrderView:
        """Raises OrderRefused. An unpaid order of the same work is used again."""
        if not self.offered(view):
            raise OrderRefused("nothing")
        tariff, now = self._tariffs.fix, utc_now()
        async with self._sessions.begin() as session:
            repository = OrderRepository(session)
            # The lock also keeps two presses of the button from making two orders.
            document = await CheckRepository(session).locked_document(view.document_id)
            if document is None or document.user_id != user_id:
                raise OrderRefused("gone")
            if document.id in await repository.bought_documents(user_id):
                raise OrderRefused("bought")
            order = await repository.open_order(document.id, FIX)
            if order is None or order.price != tariff.price or order.expires_at <= now:
                order = Order(
                    user_id=user_id,
                    document_id=document.id,
                    template_id=document.template_id,
                    tariff=FIX,
                    price=tariff.price,
                    expires_at=min(now + OFFER_TIME, document.delete_at),
                    status=OrderStatus.CREATED,
                    attempts_left=0,
                )
                await repository.add(order)
            return order_view(order)

    async def opened(self, user_id: int) -> list[OrderView]:
        async with self._sessions() as session:
            orders = await OrderRepository(session).opened_orders(user_id, ORDERS_SHOWN)
        return [order_view(order) for order in orders]

    async def expire(self) -> None:
        """Close offers that were not paid and periods that are over."""
        for status in (OrderStatus.CREATED, OrderStatus.DELIVERED):
            async with self._sessions() as session:
                ids = await OrderRepository(session).outdated(status, utc_now())
            for order_id in ids:
                await self._expire(order_id, status)

    async def _expire(self, order_id: int, status: OrderStatus) -> None:
        now = utc_now()
        async with self._sessions.begin() as session:
            repository = OrderRepository(session)
            order = await repository.locked(order_id)
            if order is None or order.status != status or order.expires_at > now:
                return
            if await repository.active_fix(order_id):
                return
            pending = await repository.payments(order_id, PaymentStatus.PENDING)
            if any(payment.created_at > now - PAYMENT_TIME for payment in pending):
                return  # The student is paying right now.
            change_status(order, OrderStatus.EXPIRED)
