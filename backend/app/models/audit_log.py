from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sqlalchemy import ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.models.gym import Gym
    from app.models.user import User


class AuditAction(StrEnum):
    USER_REGISTERED = "auth.user_registered"
    LOGIN_SUCCEEDED = "auth.login_succeeded"
    LOGIN_FAILED = "auth.login_failed"
    LOGOUT = "auth.logout"
    LOGOUT_ALL = "auth.logout_all"
    REFRESH_TOKEN_REUSE_DETECTED = "auth.refresh_token_reuse_detected"  # noqa: S105 - event name
    ORGANIZATION_CREATED = "organization.created"
    GYM_CREATED = "gym.created"
    GYM_UPDATED = "gym.updated"
    STAFF_INVITED = "staff.invited"
    STAFF_INVITATION_REVOKED = "staff.invitation_revoked"
    STAFF_INVITATION_ACCEPTED = "staff.invitation_accepted"
    STAFF_UPDATED = "staff.updated"
    STAFF_REMOVED = "staff.removed"
    MEMBER_CREATED = "member.created"
    MEMBER_UPDATED = "member.updated"
    MEMBER_STATUS_CHANGED = "member.status_changed"
    MEMBER_PHOTO_UPDATED = "member.photo_updated"
    MEMBER_PHOTO_REMOVED = "member.photo_removed"
    PLAN_CREATED = "plan.created"
    PLAN_UPDATED = "plan.updated"
    PLAN_ACTIVATED = "plan.activated"
    PLAN_DEACTIVATED = "plan.deactivated"
    SUBSCRIPTION_CREATED = "subscription.created"
    SUBSCRIPTION_RENEWED = "subscription.renewed"
    SUBSCRIPTION_CANCELLED = "subscription.cancelled"
    BILLING_SETTINGS_UPDATED = "billing.settings_updated"
    INVOICE_ISSUED = "invoice.issued"
    INVOICE_UPDATED = "invoice.updated"
    INVOICE_CANCELLED = "invoice.cancelled"
    PAYMENT_RECORDED = "payment.recorded"
    PAYMENT_APPROVED = "payment.approved"
    PAYMENT_REJECTED = "payment.rejected"
    PAYMENT_CANCELLED = "payment.cancelled"
    PAYMENT_COMPLETED = "payment.completed"
    PAYMENT_FAILED = "payment.failed"
    PAYMENT_REFUNDED = "payment.refunded"
    PAYMENT_PROOF_UPLOADED = "payment.proof_uploaded"
    ONLINE_PAYMENT_INITIATED = "payment.online_initiated"
    NOTIFICATION_PREFERENCES_UPDATED = "member.notification_preferences_updated"
    REMINDERS_RUN = "reminders.run"
    # Attendance (Milestone 4)
    ATTENDANCE_MANUAL_CHECK_IN = "attendance.manual_check_in"
    ATTENDANCE_MANUAL_CHECK_OUT = "attendance.manual_check_out"
    ATTENDANCE_CORRECTED = "attendance.corrected"
    ATTENDANCE_VOIDED = "attendance.voided"
    MEMBER_APP_INVITED = "member_app.invited"
    MEMBER_APP_LINKED = "member_app.linked"
    MEMBER_APP_ACCESS_REVOKED = "member_app.access_revoked"
    # Trainers & workouts (Milestone 5)
    TRAINER_CREATED = "trainer.created"
    TRAINER_UPDATED = "trainer.updated"
    TRAINER_STATUS_CHANGED = "trainer.status_changed"
    TRAINER_PHOTO_UPDATED = "trainer.photo_updated"
    TRAINER_PHOTO_REMOVED = "trainer.photo_removed"
    TRAINER_ACCOUNT_LINKED = "trainer.account_linked"
    TRAINER_INVITED = "trainer.invited"
    TRAINER_TIME_OFF_ADDED = "trainer.time_off_added"
    TRAINER_TIME_OFF_REMOVED = "trainer.time_off_removed"
    TRAINER_AVAILABILITY_UPDATED = "trainer.availability_updated"
    TRAINER_MEMBER_LINKED = "trainer.member_linked"
    TRAINER_MEMBER_UNLINKED = "trainer.member_unlinked"
    EXERCISE_CREATED = "exercise.created"
    EXERCISE_UPDATED = "exercise.updated"
    EXERCISE_ARCHIVED = "exercise.archived"
    EXERCISE_RESTORED = "exercise.restored"
    WORKOUT_PLAN_CREATED = "workout_plan.created"
    WORKOUT_PLAN_UPDATED = "workout_plan.updated"
    WORKOUT_PLAN_STATUS_CHANGED = "workout_plan.status_changed"
    WORKOUT_PLAN_PUBLISHED = "workout_plan.published"
    WORKOUT_PLAN_DUPLICATED = "workout_plan.duplicated"
    WORKOUT_PLAN_DRAFT_DISCARDED = "workout_plan.draft_discarded"
    WORKOUT_ASSIGNED = "workout.assigned"
    WORKOUT_ASSIGNMENT_CHANGED = "workout.assignment_changed"
    SESSION_BOOKED = "session.booked"
    SESSION_CHANGED = "session.changed"
    SESSION_AVAILABILITY_OVERRIDDEN = "session.availability_overridden"
    # AI foundation (Milestone 6). Never contains message content.
    AI_CONSENT_UPDATED = "ai.consent_updated"
    AI_SETTINGS_UPDATED = "ai.settings_updated"
    AI_CONVERSATION_DELETED = "ai.conversation_deleted"
    AI_DATA_DELETED = "ai.data_deleted"
    AI_REQUEST = "ai.request"
    AI_NUTRITION_PROFILE_UPDATED = "ai.nutrition_profile_updated"  # no field values
    # Knowledge base (Milestone 6, Stage 2). Never contains document text.
    KNOWLEDGE_DOCUMENT_UPLOADED = "knowledge.document_uploaded"
    KNOWLEDGE_DOCUMENT_APPROVAL_CHANGED = "knowledge.document_approval_changed"
    KNOWLEDGE_DOCUMENT_REPROCESSED = "knowledge.document_reprocessed"
    KNOWLEDGE_DOCUMENT_DELETED = "knowledge.document_deleted"
    # Workout recommendations (Milestone 6, Stage 4). Never contains the note text.
    TRAINING_RESTRICTIONS_UPDATED = "training.restrictions_updated"


class AuditLog(UUIDPrimaryKeyMixin, Base):
    """Append-only security/audit trail.

    RLS lets the runtime role INSERT and (for its current gym) SELECT, but never UPDATE or
    DELETE. `details` must never contain secrets (passwords, tokens, hashes).
    Every column has a client-side default so inserts never need RETURNING.
    """

    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_gym_id_occurred_at", "gym_id", "occurred_at"),)

    occurred_at: Mapped[datetime] = mapped_column(default=utcnow)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    gym_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    action: Mapped[str] = mapped_column(String(100), index=True)
    target_type: Mapped[str | None] = mapped_column(String(50))
    target_id: Mapped[str | None] = mapped_column(String(64))
    ip_address: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(512))
    request_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=text("'{}'::jsonb")
    )

    actor: Mapped[User | None] = relationship(lazy="raise")
    gym: Mapped[Gym | None] = relationship(lazy="raise")
