from datetime import datetime

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin
from app.models.enums import RequestStatus, enum_column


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


class Complaint(CreatedAtMixin, Base):
    """The student says that the result of a check is wrong. Deleted together with the work."""

    __tablename__ = "complaints"

    id: Mapped[int] = mapped_column(primary_key=True)
    check_id: Mapped[int] = mapped_column(ForeignKey("checks.id", ondelete="CASCADE"), unique=True)
    # NULL when the student did not explain it.
    comment: Mapped[str | None] = mapped_column(String(1000))


class TemplateRequest(CreatedAtMixin, Base):
    """A student asks to add the requirements of a university that has no template."""

    __tablename__ = "template_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    university_name: Mapped[str] = mapped_column(String(300))
    # NULL when the student has no document.
    file_key: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[RequestStatus] = mapped_column(
        enum_column(RequestStatus, "status"), server_default=RequestStatus.NEW.value
    )
    # The university that was added for this request.
    university_id: Mapped[int | None] = mapped_column(ForeignKey("universities.id"))
    closed_at: Mapped[datetime | None]
