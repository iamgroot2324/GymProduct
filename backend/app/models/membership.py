from __future__ import annotations

import uuid
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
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

    gym: Mapped[Gym] = relationship(lazy="raise")
    user: Mapped[User] = relationship(foreign_keys=[user_id], lazy="raise")
