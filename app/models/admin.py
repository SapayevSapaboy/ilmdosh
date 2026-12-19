from datetime import date, datetime

from sqlalchemy import BigInteger, ForeignKey, String, text, true
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin
from app.models.enums import AccessStatus, AdminRole, CheckStatus, enum_column


class Admin(CreatedAtMixin, Base):
    """A person who can enter the panel. Accounts are made by app.create_admin."""

    __tablename__ = "admins"

    id: Mapped[int] = mapped_column(primary_key=True)
    login: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    # Encrypted, see app.crypto.
    totp_secret: Mapped[str] = mapped_column(String(300))
    # The time step of the last used code: a code works once.
    totp_step: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    role: Mapped[AdminRole] = mapped_column(enum_column(AdminRole, "role"))
    is_active: Mapped[bool] = mapped_column(server_default=true())


class TemplateTrial(CreatedAtMixin, Base):
    """A sample file checked against a template from the panel."""

    __tablename__ = "template_trials"

    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("templates.id"), index=True)
    actor: Mapped[str] = mapped_column(String(100))
    # NULL after the check: the sample is not kept.
    file_key: Mapped[str | None] = mapped_column(String(300))
    report_key: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[CheckStatus] = mapped_column(
        enum_column(CheckStatus, "status"), server_default=CheckStatus.QUEUED.value
    )
    started_at: Mapped[datetime | None]
    error: Mapped[str | None] = mapped_column(String(64))
    issues_count: Mapped[int] = mapped_column(server_default=text("0"))
    page_count: Mapped[int | None]


class FileAccess(CreatedAtMixin, Base):
    """A request to open a file of a student. Only the student can allow it."""

    __tablename__ = "file_access"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    actor: Mapped[str] = mapped_column(String(100))
    # A key of a text, such as "failed".
    reason: Mapped[str] = mapped_column(String(32))
    status: Mapped[AccessStatus] = mapped_column(
        enum_column(AccessStatus, "status"), server_default=AccessStatus.ASKED.value
    )
    answered_at: Mapped[datetime | None]


class DailyChecks(Base):
    """Finished checks by day. Works are deleted after two weeks, the numbers stay."""

    __tablename__ = "daily_checks"

    # The day in Tashkent.
    day: Mapped[date] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("templates.id"), primary_key=True)
    done: Mapped[int] = mapped_column(server_default=text("0"))
    failed: Mapped[int] = mapped_column(server_default=text("0"))
