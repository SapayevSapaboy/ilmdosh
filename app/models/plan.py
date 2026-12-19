from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import ForeignKey, Index, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin
from app.models.enums import AICallStatus, PlanStep, enum_column


class Plan(CreatedAtMixin, Base):
    __tablename__ = "plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    topic: Mapped[str] = mapped_column(Text)
    direction: Mapped[str] = mapped_column(Text)
    # The language of the work, as in templates.
    lang: Mapped[str] = mapped_column(String(16))
    step: Mapped[PlanStep] = mapped_column(
        enum_column(PlanStep, "step"), server_default=PlanStep.ANSWERS.value
    )
    questions: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # Answers by the index of the question. A skipped question has an empty one.
    answers: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    variants: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # Index of the chosen item in variants.
    selected: Mapped[int | None]
    # The chosen plan after the changes of the student.
    outline: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Counts the changes of the variants and of the outline: old buttons do not fit a new one.
    version: Mapped[int] = mapped_column(server_default=text("1"))
    # Written by the student only.
    goal: Mapped[str | None] = mapped_column(Text)
    tasks: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True))
    review: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    guide: Mapped[list[Any] | None] = mapped_column(JSONB(none_as_null=True))


class Source(Base):
    """A record of Crossref or OpenAlex. Nothing else is ever stored here."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id", ondelete="CASCADE"), index=True)
    # The number of the paragraph, such as "2.1".
    paragraph: Mapped[str] = mapped_column(String(8))
    title: Mapped[str] = mapped_column(Text)
    authors: Mapped[str | None] = mapped_column(Text)
    year: Mapped[int | None]
    journal: Mapped[str | None] = mapped_column(Text)
    doi: Mapped[str | None] = mapped_column(String(300))
    url: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(16))
    verified_at: Mapped[datetime | None]


class AICall(CreatedAtMixin, Base):
    """One request to the AI: for the daily limit and the expenses. No text is kept."""

    __tablename__ = "ai_calls"
    __table_args__ = (Index("ix_ai_calls_user_id_created_at", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    step: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    status: Mapped[AICallStatus] = mapped_column(enum_column(AICallStatus, "status"))
    input_tokens: Mapped[int] = mapped_column(server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(server_default=text("0"))
    # NULL when the prices are not set in ai.yaml.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
