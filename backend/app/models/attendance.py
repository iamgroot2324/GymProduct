"""Attendance: check-in/out records, their change history, QR credentials and scan attempts.

* Times are stored in UTC (timestamptz) and shown in the gym's time zone.
* Attendance history is never deleted by the application: wrong records are *voided* with a
  reason, corrections keep the previous values in `attendance_events`, and the runtime role
  has no DELETE policy on these tables (migration 0004).
* A member can have at most one open check-in per gym (`uq_attendance_records_open_visit`),
  so concurrent scans can never create two.
* QR credentials store only a SHA-256 digest of the token; consuming one is a single atomic
  UPDATE, so a credential can be used at most once even under concurrent scans.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.models.member import Member


class AttendanceMethod(StrEnum):
    QR = "qr"  # member's dynamic QR code scanned by staff
    MANUAL = "manual"  # entered by staff (reason required)


class CheckOutMethod(StrEnum):
    MANUAL = "manual"  # staff checked the member out
    AUTO = "auto"  # closed by the system after ATTENDANCE_AUTO_CLOSE_HOURS (time unknown)


class AttendanceStatus(StrEnum):
    CHECKED_IN = "checked_in"  # currently in the gym
    CHECKED_OUT = "checked_out"  # visit finished with a known check-out time
    AUTO_CLOSED = "auto_closed"  # never checked out; closed without inventing a time
    VOIDED = "voided"  # recorded in error; kept for history, excluded everywhere else


class AttendanceEventAction(StrEnum):
    CHECK_IN = "check_in"
    CHECK_OUT = "check_out"
    AUTO_CLOSE = "auto_close"
    CORRECT = "correct"
    VOID = "void"


class ScanOutcome(StrEnum):
    CHECKED_IN = "checked_in"
    INVALID = "invalid_qr"
    EXPIRED = "qr_expired"
    ALREADY_USED = "qr_already_used"
    MEMBER_NOT_ACTIVE = "member_not_active"
    NOT_ELIGIBLE = "membership_not_valid"
    VISIT_LIMIT = "visit_limit_reached"
    ALREADY_CHECKED_IN = "already_checked_in"


def _in(enum: type[StrEnum]) -> str:
    return ", ".join(f"'{item.value}'" for item in enum)


class AttendanceRecord(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One visit: check-in, optional check-out, and how/who recorded it."""

    __tablename__ = "attendance_records"
    __table_args__ = (
        # One open visit per member per gym: the database rejects a concurrent second check-in.
        Index(
            "uq_attendance_records_open_visit",
            "gym_id",
            "member_id",
            unique=True,
            postgresql_where=text("status = 'checked_in'"),
        ),
        # A QR credential can back at most one check-in.
        Index(
            "uq_attendance_records_qr_credential_id",
            "qr_credential_id",
            unique=True,
            postgresql_where=text("qr_credential_id IS NOT NULL"),
        ),
        Index("ix_attendance_records_gym_id_check_in_at", "gym_id", "check_in_at"),
        Index(
            "ix_attendance_records_gym_id_member_id_check_in_at",
            "gym_id",
            "member_id",
            "check_in_at",
        ),
        Index("ix_attendance_records_subscription_id", "subscription_id"),
        CheckConstraint(f"status IN ({_in(AttendanceStatus)})", name="status_valid"),
        CheckConstraint(f"method IN ({_in(AttendanceMethod)})", name="method_valid"),
        CheckConstraint(
            f"check_out_method IS NULL OR check_out_method IN ({_in(CheckOutMethod)})",
            name="check_out_method_valid",
        ),
        CheckConstraint(
            "check_out_at IS NULL OR check_out_at >= check_in_at", name="check_out_after_in"
        ),
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0", name="duration_non_negative"
        ),
        CheckConstraint(
            "status <> 'checked_in' OR check_out_at IS NULL", name="open_visit_has_no_check_out"
        ),
        CheckConstraint(
            "status <> 'checked_out' OR (check_out_at IS NOT NULL "
            "AND duration_seconds IS NOT NULL)",
            name="checked_out_has_time",
        ),
        CheckConstraint(
            "status <> 'voided' OR (void_reason IS NOT NULL AND voided_at IS NOT NULL)",
            name="void_has_reason",
        ),
        CheckConstraint("method <> 'qr' OR qr_credential_id IS NOT NULL", name="qr_has_credential"),
        CheckConstraint("method <> 'manual' OR note IS NOT NULL", name="manual_has_reason"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id", ondelete="RESTRICT"))
    # The subscription that allowed the visit (visit limits are counted against it).
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("member_subscriptions.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(20))
    method: Mapped[str] = mapped_column(String(10))
    check_in_at: Mapped[datetime]
    check_out_at: Mapped[datetime | None]
    check_out_method: Mapped[str | None] = mapped_column(String(10))
    duration_seconds: Mapped[int | None]
    qr_credential_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("attendance_qr_credentials.id", ondelete="RESTRICT")
    )
    note: Mapped[str | None] = mapped_column(String(300))  # reason for a manual check-in
    checked_in_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    checked_out_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    correction_reason: Mapped[str | None] = mapped_column(String(300))
    corrected_at: Mapped[datetime | None]
    corrected_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    void_reason: Mapped[str | None] = mapped_column(String(300))
    voided_at: Mapped[datetime | None]
    voided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    member: Mapped[Member] = relationship(lazy="raise")


class AttendanceEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only history of every change to an attendance record (who, what, why, and
    the values before the change)."""

    __tablename__ = "attendance_events"
    __table_args__ = (
        Index("ix_attendance_events_record_id", "record_id"),
        Index("ix_attendance_events_gym_id_occurred_at", "gym_id", "occurred_at"),
        CheckConstraint(f"action IN ({_in(AttendanceEventAction)})", name="action_valid"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    record_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("attendance_records.id", ondelete="RESTRICT")
    )
    action: Mapped[str] = mapped_column(String(20))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reason: Mapped[str | None] = mapped_column(String(300))
    previous: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    changes: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(default=utcnow)


class AttendanceQrCredential(UUIDPrimaryKeyMixin, Base):
    """A short-lived, single-use check-in credential for one member in one gym.

    The QR code carries only the random token; this row stores its SHA-256 digest. Issuing a
    new credential revokes the member's previous unused ones, so at most one is live.
    """

    __tablename__ = "attendance_qr_credentials"
    __table_args__ = (
        Index(
            "ix_attendance_qr_credentials_gym_id_member_id_created_at",
            "gym_id",
            "member_id",
            "created_at",
        ),
        Index("ix_attendance_qr_credentials_expires_at", "expires_at"),
        CheckConstraint("expires_at > created_at", name="expires_after_creation"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id", ondelete="CASCADE"))
    issued_to_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    consumed_at: Mapped[datetime | None]
    consumed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[datetime | None]


class AttendanceScanAttempt(UUIDPrimaryKeyMixin, Base):
    """Every QR scan, accepted or rejected (append-only): powers the dashboard's
    accepted/rejected figures and makes abuse visible."""

    __tablename__ = "attendance_scan_attempts"
    __table_args__ = (
        Index("ix_attendance_scan_attempts_gym_id_occurred_at", "gym_id", "occurred_at"),
        CheckConstraint(f"outcome IN ({_in(ScanOutcome)})", name="outcome_valid"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    scanned_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    outcome: Mapped[str] = mapped_column(String(30))
    member_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("members.id", ondelete="CASCADE")
    )
    record_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("attendance_records.id", ondelete="RESTRICT")
    )
    occurred_at: Mapped[datetime] = mapped_column(default=utcnow)
