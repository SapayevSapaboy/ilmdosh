"""What the panel only shows: orders, errors, works, the log of actions and statistics."""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from app.db import Sessions
from app.models import AuditLog, Check, Complaint, Document, FileAccess, Fix, Order, Payment, User
from app.models.enums import CheckStatus, FixStatus, OrderStatus, PaymentStatus
from app.repositories.panel import PAGE_SIZE, PanelRepository
from app.services.checks import RETRYABLE
from app.services.fixes import restartable as fix_restartable
from app.services.limits import day_start, today, utc_now

# The fault of the program or of the server, not of the file.
OURS = (*sorted(RETRYABLE), "integrity", "nothing_fixed")
# Decisions of people, not errors.
NOT_ERRORS = ("refunded", "other_work")
STUCK_AFTER = timedelta(minutes=10)
ERROR_FILTERS = ("ours", "integrity", "stuck", "all")
ERRORS_SHOWN = 100


@dataclass(frozen=True)
class OrderFilter:
    text: str = ""
    # One of OrderStatus, or what waits for a decision: "refunds" or "reviews".
    status: str = ""
    provider: str = ""
    start: date | None = None
    end: date | None = None
    page: int = 1


@dataclass(frozen=True)
class WorkFilter:
    text: str = ""
    # The status of the last check, one of CheckStatus.
    status: str = ""
    start: date | None = None
    end: date | None = None
    page: int = 1


USER_STATES = ("active", "left")


@dataclass(frozen=True)
class UserFilter:
    text: str = ""
    # active, left or empty for everybody.
    state: str = ""
    page: int = 1


@dataclass(frozen=True)
class UserCounts:
    total: int
    active: int
    left: int


@dataclass(frozen=True)
class WorkRow:
    id: int
    created_at: datetime
    telegram_id: int
    # None while the work has no check yet.
    status: CheckStatus | None
    issues_count: int | None
    page_count: int | None
    fixed: bool


@dataclass(frozen=True)
class OrderRow:
    order: Order
    telegram_id: int
    payments: list[Payment]


@dataclass(frozen=True)
class OrderPage(OrderRow):
    fixes: list[Fix] = field(default_factory=list)
    # Payments marked as returned whose student has not been told yet.
    undoable: set[int] = field(default_factory=set)


@dataclass(frozen=True)
class Failure:
    """A check or a fix that has not succeeded."""

    kind: str
    id: int
    document_id: int
    order_id: int | None
    status: str
    error: str | None
    detail: str | None
    moment: datetime
    restartable: bool
    # The file that was paid for: only an administrator can repeat it.
    is_first: bool = False


@dataclass(frozen=True)
class DocumentPage:
    document: Document
    name: str
    checks: list[Check]
    fixes: list[Fix]
    access: list[FileAccess]
    complaints: list[tuple[Complaint, int]]


@dataclass(frozen=True)
class Todo:
    requests: int
    refunds: int
    reviews: int
    failures: int
    complaints: int


@dataclass
class Numbers:
    """Of a day or of a university."""

    done: int = 0
    failed: int = 0
    orders: int = 0
    revenue: int = 0
    refunds: int = 0
    ai_cost: Decimal = Decimal(0)

    @property
    def conversion(self) -> float | None:
        """Paid orders for every hundred successful checks."""
        return 100 * self.orders / self.done if self.done else None


@dataclass(frozen=True)
class Statistics:
    days: list[tuple[date, Numbers]]
    total: Numbers


class Overview:
    def __init__(self, sessions: Sessions) -> None:
        self._sessions = sessions

    async def todo(self) -> Todo:
        since = utc_now() - timedelta(days=1)
        async with self._sessions() as session:
            return Todo(*await PanelRepository(session).todo(OURS, since))

    async def orders(self, query: OrderFilter) -> tuple[list[OrderRow], bool]:
        text = query.text.strip().lstrip("№#").strip()
        async with self._sessions() as session:
            repository = PanelRepository(session)
            rows = await repository.orders(
                text=text,
                status=OrderStatus(query.status) if query.status in set(OrderStatus) else None,
                refunds=query.status == "refunds",
                reviews=query.status == "reviews",
                provider=query.provider,
                start=day_start(query.start) if query.start else None,
                end=day_start(query.end + timedelta(days=1)) if query.end else None,
                page=query.page,
            )
            shown = rows[:PAGE_SIZE]
            payments = await repository.payments([order.id for order, _ in shown])
        found = [
            OrderRow(order, telegram_id, [p for p in payments if p.order_id == order.id])
            for order, telegram_id in shown
        ]
        return found, len(rows) > PAGE_SIZE

    async def works(self, query: WorkFilter) -> tuple[list[WorkRow], bool]:
        """Works that are kept, newest first. A deleted work is no longer listed."""
        async with self._sessions() as session:
            rows = await PanelRepository(session).documents(
                text=query.text.strip().lstrip("№#").strip(),
                status=CheckStatus(query.status) if query.status in set(CheckStatus) else None,
                start=day_start(query.start) if query.start else None,
                end=day_start(query.end + timedelta(days=1)) if query.end else None,
                page=query.page,
            )
        return [WorkRow(**row) for row in rows[:PAGE_SIZE]], len(rows) > PAGE_SIZE

    async def users(self, query: UserFilter) -> tuple[list[User], bool]:
        async with self._sessions() as session:
            rows = await PanelRepository(session).users(query.text.strip(), query.state, query.page)
        return rows[:PAGE_SIZE], len(rows) > PAGE_SIZE

    async def user_counts(self) -> UserCounts:
        async with self._sessions() as session:
            return UserCounts(**await PanelRepository(session).user_counts())

    async def order(self, order_id: int) -> OrderPage | None:
        async with self._sessions() as session:
            repository = PanelRepository(session)
            row = await repository.order(order_id)
            if row is None:
                return None
            payments = await repository.payments([order_id])
            undoable = await repository.undoable_refunds(order_id)
            return OrderPage(*row, payments, await repository.fixes(order_id=order_id), undoable)

    async def failures(self, kind: str) -> list[Failure]:
        """The newest first. kind is one of ERROR_FILTERS."""
        codes = {"ours": OURS, "integrity": ("integrity",)}.get(kind)
        stuck = utc_now() - STUCK_AFTER if kind == "stuck" else None
        async with self._sessions() as session:
            repository = PanelRepository(session)
            checks = await repository.failed_checks(codes, stuck, ERRORS_SHOWN)
            fixes = await repository.failed_fixes(codes, NOT_ERRORS, stuck, ERRORS_SHOWN)
        found = [
            Failure(
                kind="check",
                id=check.id,
                document_id=check.document_id,
                order_id=None,
                status=check.status,
                error=check.error,
                detail=check.error_detail,
                moment=check.finished_at or check.started_at or check.created_at,
                restartable=check.status == CheckStatus.FAILED,
            )
            for check in checks
        ]
        found += [
            Failure(
                kind="fix",
                id=fix.id,
                document_id=fix.document_id,
                order_id=fix.order_id,
                status=fix.status,
                error=fix.error,
                detail=fix.error_detail,
                moment=fix.finished_at or fix.started_at or fix.created_at,
                restartable=fix.status == FixStatus.FAILED and fix_restartable(fix, order),
                is_first=fix.is_first,
            )
            for fix, order in fixes
        ]
        return sorted(found, key=lambda failure: failure.moment, reverse=True)[:ERRORS_SHOWN]

    async def document(self, document_id: int) -> DocumentPage | None:
        async with self._sessions() as session:
            repository = PanelRepository(session)
            row = await repository.document(document_id)
            if row is None:
                return None
            document, name = row
            return DocumentPage(
                document,
                name or "",
                await repository.checks(document_id),
                await repository.fixes(document_id=document_id),
                await repository.access(document_id),
                await repository.complaint_rows(document_id),
            )

    async def complaints(self) -> list[tuple[Complaint, int]]:
        """The newest ones, each with the number of the work. They disappear with the work."""
        async with self._sessions() as session:
            return await PanelRepository(session).complaint_rows()

    async def audit(self, page: int) -> tuple[list[AuditLog], bool]:
        async with self._sessions() as session:
            found = await PanelRepository(session).audit(page)
        return found[:PAGE_SIZE], len(found) > PAGE_SIZE

    async def statistics(self, days: int) -> Statistics:
        last = today()
        first = last - timedelta(days=days - 1)
        by_day = {first + timedelta(days=n): Numbers() for n in range(days)}
        total = Numbers()
        async with self._sessions() as session:
            repository, start = PanelRepository(session), day_start(first)
            rows = [
                *await repository.checks_by_day(first),
                *await repository.orders_by_day(start),
                *await repository.money_by_day(
                    start,
                    (PaymentStatus.PAID, PaymentStatus.REFUND_PENDING, PaymentStatus.REFUNDED),
                ),
            ]
            costs = await repository.ai_cost_by_day(start)
        for row in rows:
            values = dict(row)
            day = values.pop("day")
            for numbers in (by_day.get(day), total):
                _add(numbers, values)
        for row in costs:
            for numbers in (by_day.get(row["day"]), total):
                _add(numbers, {"ai_cost": row["ai_cost"]})
        return Statistics(days=sorted(by_day.items(), reverse=True), total=total)


def _add(numbers: Numbers | None, values: dict) -> None:
    if numbers is not None:
        for name, value in values.items():
            setattr(numbers, name, getattr(numbers, name) + (value or 0))
