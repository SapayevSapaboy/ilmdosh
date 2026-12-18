from datetime import datetime

from sqlalchemy import ForeignKey, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin
from app.models.enums import OrderStatus, enum_column


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # NULL for plan-only orders, or after the document row has been deleted.
    document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), index=True
    )
    tariff: Mapped[str] = mapped_column(String(32))
    price: Mapped[int] = mapped_column(comment="UZS (so'm), not tiyin")
    attempts_left: Mapped[int] = mapped_column(server_default=text("0"))
    expires_at: Mapped[datetime | None]
    status: Mapped[OrderStatus] = mapped_column(
        enum_column(OrderStatus, "status"), server_default=OrderStatus.CREATED.value
    )


class Payment(CreatedAtMixin, Base):
    __tablename__ = "payments"
    __table_args__ = (UniqueConstraint("provider", "transaction_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    transaction_id: Mapped[str] = mapped_column(String(128))
    amount: Mapped[int] = mapped_column(comment="UZS (so'm), not tiyin")
    status: Mapped[str] = mapped_column(String(32))
