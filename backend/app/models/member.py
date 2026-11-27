from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.models.gym import Gym


class MemberStatus(StrEnum):
    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"


class Gender(StrEnum):
    FEMALE = "female"
    MALE = "male"
    NON_BINARY = "non_binary"
    OTHER = "other"
    PREFER_NOT_TO_SAY = "prefer_not_to_say"


def _in(values: type[StrEnum]) -> str:
    return ", ".join(f"'{v.value}'" for v in values)


class Member(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A gym customer. Tenant data: every row belongs to exactly one gym (RLS-protected)."""

    __tablename__ = "members"
    __table_args__ = (
        UniqueConstraint("gym_id", "member_code"),
        # An email identifies one member per gym (case-insensitive: stored lower-case).
        Index(
            "uq_members_gym_id_email",
            "gym_id",
            "email",
            unique=True,
            postgresql_where=text("email IS NOT NULL"),
        ),
        Index("ix_members_gym_id_status", "gym_id", "status"),
        Index("ix_members_gym_id_joined_on", "gym_id", "joined_on"),
        Index("ix_members_gym_id_full_name", "gym_id", "full_name"),
        CheckConstraint("email IS NULL OR email = lower(email)", name="email_lowercase"),
        CheckConstraint("email IS NOT NULL OR phone IS NOT NULL", name="has_contact"),
        CheckConstraint(f"status IN ({_in(MemberStatus)})", name="status_valid"),
        CheckConstraint(f"gender IS NULL OR gender IN ({_in(Gender)})", name="gender_valid"),
        CheckConstraint("char_length(btrim(full_name)) > 0", name="full_name_not_blank"),
        CheckConstraint("char_length(btrim(member_code)) > 0", name="member_code_not_blank"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    member_code: Mapped[str] = mapped_column(String(20))
    full_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(32))
    date_of_birth: Mapped[date | None]
    gender: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(String(300))
    emergency_contact_name: Mapped[str | None] = mapped_column(String(120))
    emergency_contact_phone: Mapped[str | None] = mapped_column(String(32))
    joined_on: Mapped[date]
    status: Mapped[str] = mapped_column(
        String(20), default=MemberStatus.ACTIVE.value, server_default=MemberStatus.ACTIVE.value
    )
    status_reason: Mapped[str | None] = mapped_column(String(300))
    status_changed_at: Mapped[datetime | None]
    notes: Mapped[str | None] = mapped_column(Text)
    has_photo: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    gym: Mapped[Gym] = relationship(lazy="raise")


class MemberPhoto(Base):
    """Profile photo bytes, kept in the database so tenant isolation (RLS) covers them too
    and no user-controlled file paths exist. Validated (type sniffing, size) before storage."""

    __tablename__ = "member_photos"
    __table_args__ = (
        CheckConstraint(
            "content_type IN ('image/jpeg', 'image/png', 'image/webp')", name="content_type_valid"
        ),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), primary_key=True
    )
    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"), index=True)
    content_type: Mapped[str] = mapped_column(String(30))
    size_bytes: Mapped[int]
    data: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)

    member: Mapped[Member] = relationship(lazy="raise")
