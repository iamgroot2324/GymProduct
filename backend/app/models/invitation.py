from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.rbac import INVITABLE_ROLES
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.gym import Gym
    from app.models.user import User


class InvitationStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REVOKED = "revoked"
    EXPIRED = "expired"


_INVITABLE_ROLE_VALUES = ", ".join(f"'{role.value}'" for role in sorted(INVITABLE_ROLES))


class StaffInvitation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An invitation for someone (identified by email) to join a gym with a staff role.

    Only a SHA-256 digest of the invitation token is stored. Expiry is enforced on read:
    a `pending` row whose `expires_at` has passed is treated (and lazily marked) as expired.
    """

    __tablename__ = "staff_invitations"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        # Staff roles, or "member" for member-app access (then member_id says which member).
        CheckConstraint(f"role IN ({_INVITABLE_ROLE_VALUES}, 'member')", name="role_valid"),
        CheckConstraint(
            "(role = 'member') = (member_id IS NOT NULL)", name="member_link_consistent"
        ),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')", name="status_valid"
        ),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
        # At most one open invitation per email per gym.
        Index(
            "uq_staff_invitations_gym_id_email_pending",
            "gym_id",
            "email",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_staff_invitations_gym_id_status_created_at", "gym_id", "status", "created_at"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    email: Mapped[str] = mapped_column(String(320))
    role: Mapped[str] = mapped_column(String(20))
    member_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE")
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(
        String(20),
        default=InvitationStatus.PENDING.value,
        server_default=InvitationStatus.PENDING.value,
    )
    invited_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime]
    accepted_at: Mapped[datetime | None]
    accepted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[datetime | None]
    revoked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    gym: Mapped[Gym] = relationship(lazy="raise")
    invited_by: Mapped[User | None] = relationship(foreign_keys=[invited_by_user_id], lazy="raise")

    def effective_status(self, now: datetime) -> InvitationStatus:
        status = InvitationStatus(self.status)
        if status is InvitationStatus.PENDING and self.expires_at <= now:
            return InvitationStatus.EXPIRED
        return status
