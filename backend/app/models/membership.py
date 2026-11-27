from __future__ import annotations

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.rbac import GymRole
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.gym import Gym
    from app.models.user import User


class MembershipStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


_ROLE_VALUES = ", ".join(f"'{role.value}'" for role in GymRole)


class GymMembership(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Grants a user a role in one gym. The single source of truth for gym access."""

    __tablename__ = "gym_memberships"
    __table_args__ = (
        UniqueConstraint("gym_id", "user_id"),
        CheckConstraint(f"role IN ({_ROLE_VALUES})", name="role_valid"),
        CheckConstraint("status IN ('active', 'suspended')", name="status_valid"),
        # A member-app login is tied to exactly one member record; staff logins never are.
        CheckConstraint(
            "(role = 'member') = (member_id IS NOT NULL)", name="member_link_consistent"
        ),
        Index(
            "uq_gym_memberships_gym_id_member_id",
            "gym_id",
            "member_id",
            unique=True,
            postgresql_where=text("member_id IS NOT NULL"),
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(
        String(20),
        default=MembershipStatus.ACTIVE.value,
        server_default=MembershipStatus.ACTIVE.value,
    )
    invited_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    member_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE")
    )

    gym: Mapped[Gym] = relationship(lazy="raise")
    user: Mapped[User] = relationship(foreign_keys=[user_id], lazy="raise")
