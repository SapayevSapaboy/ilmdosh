from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin
from app.models.enums import FixStatus, NoticeKind, OrderStatus, PaymentStatus, enum_column


class Order(CreatedAtMixin, Base):
    __tablename__ = "orders"
    __table_args__ = (
        # One free file for a student. A file that could not be fixed is cancelled.
        Index(
            "uq_orders_free",
            "user_id",
            unique=True,
            postgresql_where=text("tariff = 'free' AND status <> 'cancelled'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # NULL for plan-only orders, or after the document row has been deleted.
    document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), index=True
    )
    # The requirements that were bought. NULL for plan-only orders.
    template_id: Mapped[int | None] = mapped_column(ForeignKey("templates.id"))
    tariff: Mapped[str] = mapped_column(String(32))
    price: Mapped[int] = mapped_column(comment="UZS (so'm), not tiyin")
    attempts_left: Mapped[int] = mapped_column(server_default=text("0"))
    # Until payment: how long the offer is valid. After it: how long files can be sent.
    expires_at: Mapped[datetime | None]
    # NULL for a free order: it is neither a sale nor something to be returned.
    paid_at: Mapped[datetime | None]
    status: Mapped[OrderStatus] = mapped_column(
        enum_column(OrderStatus, "status"), server_default=OrderStatus.CREATED.value
    )
    # Hashes of a sample of the work, to recognise its next versions without keeping the text.
    fingerprint: Mapped[list[Any] | None] = mapped_column(JSONB)


class Payment(CreatedAtMixin, Base):
    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("provider", "transaction_id"),
        CheckConstraint("amount > 0", name="positive_amount"),
        # An order is opened once, whatever the providers send.
        Index(
            "uq_payments_paid_order",
            "order_id",
            unique=True,
            postgresql_where=text("status = 'paid'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    transaction_id: Mapped[str] = mapped_column(String(128))
    amount: Mapped[int] = mapped_column(comment="UZS (so'm), not tiyin")
    status: Mapped[PaymentStatus] = mapped_column(enum_column(PaymentStatus, "status"))
    # Number of the payment in the cabinet of the provider, when it differs from transaction_id.
    reference: Mapped[str | None] = mapped_column(String(64))
    provider_time: Mapped[int | None] = mapped_column(
        BigInteger, comment="Creation time at the provider, ms"
    )
    performed_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    reason: Mapped[int | None] = mapped_column(SmallInteger)


class Fix(CreatedAtMixin, Base):
    """One file fixed within a paid order."""

    __tablename__ = "fixes"
    __table_args__ = (
        Index(
            "uq_fixes_active_order",
            "order_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running', 'review')"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[FixStatus] = mapped_column(
        enum_column(FixStatus, "status"), server_default=FixStatus.QUEUED.value
    )
    # The file that was paid for. The others are sent again later.
    is_first: Mapped[bool]
    tries: Mapped[int] = mapped_column(server_default=text("0"))
    # Error code only, never dissertation text.
    error: Mapped[str | None] = mapped_column(String(64))
    # The type and the place of an internal error, or the code of IntegrityError.
    error_detail: Mapped[str | None] = mapped_column(String(200))
    similarity: Mapped[float | None]
    fixed_count: Mapped[int] = mapped_column(server_default=text("0"))
    remaining_count: Mapped[int] = mapped_column(server_default=text("0"))
    result_key: Mapped[str | None] = mapped_column(String(300))
    changes_key: Mapped[str | None] = mapped_column(String(300))
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    # The status that the progress message shows now, "" before the first message.
    shown_status: Mapped[str] = mapped_column(String(16), server_default="", index=True)


class Notice(CreatedAtMixin, Base):
    """A message to send. It is written together with the change that it tells about."""

    __tablename__ = "notices"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[NoticeKind] = mapped_column(enum_column(NoticeKind, "kind"))
    # What the message is about: an order, a request for a university, a request to open a file
    # or a complaint.
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    request_id: Mapped[int | None] = mapped_column(ForeignKey("template_requests.id"))
    access_id: Mapped[int | None] = mapped_column(ForeignKey("file_access.id", ondelete="CASCADE"))
    complaint_id: Mapped[int | None] = mapped_column(
        ForeignKey("complaints.id", ondelete="CASCADE")
    )
    payment_id: Mapped[int | None] = mapped_column(ForeignKey("payments.id"))
    fix_id: Mapped[int | None] = mapped_column(ForeignKey("fixes.id", ondelete="CASCADE"))
    sent_at: Mapped[datetime | None] = mapped_column(index=True)
    # Not sent before this moment, so that the administrator can still undo the change.
    send_after: Mapped[datetime | None]
