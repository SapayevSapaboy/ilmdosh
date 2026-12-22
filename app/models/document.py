from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, String, false, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin
from app.models.enums import CheckStatus, enum_column


class Document(CreatedAtMixin, Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("templates.id"))
    file_key: Mapped[str] = mapped_column(String(300))
    # As the student named the file. It may hold a name, so it goes with the work.
    file_name: Mapped[str | None] = mapped_column(String(255))
    # Unknown until the worker has parsed the file.
    text_hash: Mapped[str | None] = mapped_column(String(64))
    delete_at: Mapped[datetime] = mapped_column(index=True)


class Check(CreatedAtMixin, Base):
    __tablename__ = "checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[CheckStatus] = mapped_column(
        enum_column(CheckStatus, "status"), server_default=CheckStatus.QUEUED.value
    )
    issues_count: Mapped[int] = mapped_column(server_default=text("0"))
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    # Error code only, never dissertation text.
    error: Mapped[str | None] = mapped_column(String(500))
    # The type and the place of an internal error.
    error_detail: Mapped[str | None] = mapped_column(String(200))
    page_count: Mapped[int | None]
    report_key: Mapped[str | None] = mapped_column(String(300))
    # The student says that this is a dissertation, although it does not look like one.
    confirmed: Mapped[bool] = mapped_column(server_default=false())
    # An old DOC file was converted before the check.
    converted: Mapped[bool] = mapped_column(server_default=false())
    # The Telegram message that shows the progress.
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    # The status that the progress message shows now, "" before the first one.
    shown_status: Mapped[str] = mapped_column(String(16), server_default="", index=True)


class Issue(Base):
    __tablename__ = "issues"

    id: Mapped[int] = mapped_column(primary_key=True)
    check_id: Mapped[int] = mapped_column(ForeignKey("checks.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(64))
    severity: Mapped[str] = mapped_column(String(16))
    count: Mapped[int] = mapped_column(server_default=text("1"))
    # Pages and section numbers only, never the words of the dissertation.
    location: Mapped[str | None] = mapped_column(String(300))
    message_key: Mapped[str] = mapped_column(String(128))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    auto_fixable: Mapped[bool] = mapped_column(server_default=false())
    fixed: Mapped[bool] = mapped_column(server_default=false())
