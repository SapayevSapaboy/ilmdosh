from datetime import datetime

from sqlalchemy import BigInteger, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin


class User(CreatedAtMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    lang: Mapped[str] = mapped_column(String(8), server_default="uz")
    university_id: Mapped[int | None] = mapped_column(ForeignKey("universities.id"))
    consent_at: Mapped[datetime | None]
    # Kept only after the consent, which tells about it.
    username: Mapped[str | None] = mapped_column(String(32))
    seen_at: Mapped[datetime | None]
    # When the student stopped the bot; None while it is not stopped.
    left_at: Mapped[datetime | None]
