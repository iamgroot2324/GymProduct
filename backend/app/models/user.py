from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, String, true
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A global identity. Gym access comes only from `GymMembership` rows."""

    __tablename__ = "users"
    __table_args__ = (
        # Emails are normalised to lower case by the API; the constraint guarantees that
        # the unique index is effectively case-insensitive.
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint("char_length(btrim(full_name)) > 0", name="full_name_not_blank"),
    )

    email: Mapped[str] = mapped_column(String(320), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    last_login_at: Mapped[datetime | None]

    def __repr__(self) -> str:  # never include email/hash in reprs that may reach logs
        return f"<User id={self.id}>"
