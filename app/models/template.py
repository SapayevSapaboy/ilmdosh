from datetime import date
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.enums import TemplateStatus, UniversityType, enum_column


class University(Base):
    __tablename__ = "universities"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    region: Mapped[str | None] = mapped_column(String(100))
    type: Mapped[UniversityType] = mapped_column(enum_column(UniversityType, "type"))
    is_active: Mapped[bool] = mapped_column(server_default=true())


class Template(Base):
    __tablename__ = "templates"
    __table_args__ = (
        UniqueConstraint(
            "university_id", "faculty", "lang", "version", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint(
            "status <> 'approved' OR (source_name IS NOT NULL AND source_date IS NOT NULL)",
            name="approved_source",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # NULL means the common template shared by all universities.
    university_id: Mapped[int | None] = mapped_column(ForeignKey("universities.id"))
    faculty: Mapped[str | None] = mapped_column(String(300))
    lang: Mapped[str] = mapped_column(String(16))
    version: Mapped[int]
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    source_name: Mapped[str | None] = mapped_column(String(500))
    source_date: Mapped[date | None]
    status: Mapped[TemplateStatus] = mapped_column(
        enum_column(TemplateStatus, "status"), server_default=TemplateStatus.DRAFT.value
    )
