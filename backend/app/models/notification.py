from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.models.member import Member


class NotificationKind(StrEnum):
    MEMBERSHIP_EXPIRING = "membership_expiring"  # also the renewal prompt
    MEMBERSHIP_EXPIRED = "membership_expired"
    INVOICE_DUE_SOON = "invoice_due_soon"
    INVOICE_OVERDUE = "invoice_overdue"  # outstanding balance past due
    PAYMENT_FAILED = "payment_failed"
    # Attendance (Milestone 4), staff in-app only.
    CHECK_IN_DENIED = "check_in_denied"  # suspended/expired member tried to check in
    MEMBER_INACTIVE = "member_inactive"  # current membership but no recent visit
    # Training (Milestone 5)
    WORKOUT_ASSIGNED = "workout_assigned"
    WORKOUT_PLAN_UPDATED = "workout_plan_updated"
    SESSION_BOOKED = "session_booked"
    SESSION_REMINDER = "session_reminder"  # upcoming session (within 24 hours)
    SESSION_RESCHEDULED = "session_rescheduled"
    SESSION_CANCELLED = "session_cancelled"
    SESSION_MISSED = "session_missed"  # the member did not attend
    SESSION_UNCONFIRMED = "session_unconfirmed"  # trainer: record the session outcome
    SESSION_CONFIRMATION_REQUESTED = "session_confirmation_requested"  # trainer: member booked
    SESSION_CONFIRMED = "session_confirmed"
    WORKOUT_REMINDER = "workout_reminder"
    WORKOUT_MISSED = "workout_missed"  # weekly: fewer workouts than the plan's target
    PAYMENT_RECEIVED = "payment_received"  # member app: payment confirmation


class NotificationChannel(StrEnum):
    IN_APP = "in_app"  # shown to the gym's staff in the dashboard
    EMAIL = "email"  # sent to the member, only with their recorded consent


class NotificationStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"  # retried until MAX_ATTEMPTS
    SKIPPED = "skipped"


def _in(values: type[StrEnum]) -> str:
    return ", ".join(f"'{v.value}'" for v in values)


class Notification(UUIDPrimaryKeyMixin, Base):
    """Notification history. `dedupe_key` + channel is unique per gym, so a reminder can be
    created at most once no matter how often the scheduler runs."""

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("gym_id", "channel", "dedupe_key"),
        Index("ix_notifications_gym_id_created_at", "gym_id", "created_at"),
        Index("ix_notifications_gym_id_status", "gym_id", "status"),
        # Personal inboxes (Milestone 5): a member's notifications and staff-targeted ones.
        Index("ix_notifications_gym_id_member_id", "gym_id", "member_id"),
        Index("ix_notifications_recipient_user_id_created_at", "recipient_user_id", "created_at"),
        CheckConstraint(f"kind IN ({_in(NotificationKind)})", name="kind_valid"),
        CheckConstraint(f"channel IN ({_in(NotificationChannel)})", name="channel_valid"),
        CheckConstraint(f"status IN ({_in(NotificationStatus)})", name="status_valid"),
        CheckConstraint("audience IN ('staff', 'member')", name="audience_valid"),
        CheckConstraint(
            "audience <> 'member' OR member_id IS NOT NULL", name="member_audience_has_member"
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    member_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(30))
    channel: Mapped[str] = mapped_column(String(10))
    dedupe_key: Mapped[str] = mapped_column(String(150))
    recipient: Mapped[str | None] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10))
    attempts: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(String(300))
    related_type: Mapped[str | None] = mapped_column(String(30))
    related_id: Mapped[uuid.UUID | None]
    # Milestone 5: "staff" notifications appear in the gym's staff inbox (optionally aimed
    # at one staff user); "member" notifications appear only in that member's app inbox.
    audience: Mapped[str] = mapped_column(String(10), default="staff", server_default="staff")
    recipient_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    sent_at: Mapped[datetime | None]
    read_at: Mapped[datetime | None]

    member: Mapped[Member | None] = relationship(lazy="raise")


class MemberNotificationPreference(Base):
    """A member's consent to receive reminder emails. Absent row = no consent."""

    __tablename__ = "member_notification_preferences"

    member_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE"), primary_key=True
    )
    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"), index=True)
    email_reminders: Mapped[bool] = mapped_column(default=False, server_default=false())
    consent_recorded_at: Mapped[datetime | None]
    consent_recorded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    member: Mapped[Member] = relationship(lazy="raise")
