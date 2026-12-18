from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin


class Feedback(CreatedAtMixin, Base):
    """Answers under a report. They stay after the dissertation is deleted."""

    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    check_id: Mapped[int | None] = mapped_column(
        ForeignKey("checks.id", ondelete="SET NULL"), unique=True
    )
    useful: Mapped[bool | None]
    would_buy: Mapped[bool | None]
    price: Mapped[int | None] = mapped_column(comment="Asked price, UZS (so'm)")


class TemplateRequest(CreatedAtMixin, Base):
    """A student asks to add the requirements of a university that has no template."""

    __tablename__ = "template_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    university_name: Mapped[str] = mapped_column(String(300))
    # NULL when the student has no document.
    file_key: Mapped[str | None] = mapped_column(String(300))
