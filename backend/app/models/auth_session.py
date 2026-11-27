from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.models.user import User


class ClientType(StrEnum):
    """How the client stores its refresh token.

    `web`: in an HttpOnly cookie scoped to the auth endpoints (never readable by JS).
    `mobile`: returned in the response body for storage in the OS secure keystore.
    """

    WEB = "web"
    MOBILE = "mobile"


class AuthSession(UUIDPrimaryKeyMixin, Base):
    """One signed-in device/browser. Revoking it invalidates its access and refresh tokens."""

    __tablename__ = "auth_sessions"
    __table_args__ = (
        CheckConstraint("client_type IN ('web', 'mobile')", name="client_type_valid"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    client_type: Mapped[str] = mapped_column(String(10))
    user_agent: Mapped[str | None] = mapped_column(String(512))
    ip_address: Mapped[str | None] = mapped_column(INET)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_used_at: Mapped[datetime] = mapped_column(default=utcnow)
    # Absolute lifetime: refresh-token rotation can never extend a session past this.
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    revoked_reason: Mapped[str | None] = mapped_column(String(50))

    user: Mapped[User] = relationship(lazy="raise")


class RefreshToken(UUIDPrimaryKeyMixin, Base):
    """A single-use refresh token. Using it rotates it; reusing a rotated token is treated
    as theft and revokes the whole session (refresh token reuse detection)."""

    __tablename__ = "refresh_tokens"
    __table_args__ = (CheckConstraint("expires_at > created_at", name="expires_after_creation"),)

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("auth_sessions.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    rotated_at: Mapped[datetime | None]
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("refresh_tokens.id", ondelete="SET NULL")
    )

    session: Mapped[AuthSession] = relationship(lazy="raise")
