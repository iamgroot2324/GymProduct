"""Trainers, exercise library, versioned workout plans, member assignments, workout tracking and
personal-training sessions (Milestone 5).

Conventions
* Every row carries `gym_id` (RLS), except shared system exercises (`exercises.gym_id IS NULL`).
* History is never deleted: plans are archived, assignments ended, sessions cancelled, and
  versions, events and workout logs are append-only (no DELETE policies, migration 0005).
* A workout plan's content lives in immutable versions; assignments point at a version, so
  editing a plan never changes what a member was given.
* Session times are UTC instants; availability is stored as wall-clock times in the gym's time
  zone. Overlapping sessions for a trainer or a member are rejected by EXCLUDE constraints
  created in migration 0005 (btree_gist), in addition to service checks.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow

WEIGHT = Numeric(7, 2)  # kilograms, never a float


def _in(enum: type[StrEnum]) -> str:
    return ", ".join(f"'{item.value}'" for item in enum)


# --- Trainers ---------------------------------------------------------------------------------


class EmploymentStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"  # temporarily blocked (gym access suspended too)
    INACTIVE = "inactive"  # no longer working at the gym (gym access suspended too)


class TrainerProfile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A trainer's professional profile, linked to their staff login (gym membership).

    `membership_id` is NULL until the invited trainer accepts their staff invitation; the
    login itself is the existing authentication system (no separate trainer accounts).
    """

    __tablename__ = "trainer_profiles"
    __table_args__ = (
        UniqueConstraint("gym_id", "email"),
        Index("ix_trainer_profiles_gym_id_employment_status", "gym_id", "employment_status"),
        CheckConstraint(f"employment_status IN ({_in(EmploymentStatus)})", name="status_valid"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint(
            "experience_years IS NULL OR experience_years BETWEEN 0 AND 70",
            name="experience_range",
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("gym_memberships.id", ondelete="SET NULL"), unique=True
    )
    invitation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("staff_invitations.id", ondelete="SET NULL")
    )
    full_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(32))
    specializations: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    qualifications: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    experience_years: Mapped[int | None]
    bio: Mapped[str | None] = mapped_column(String(1000))
    employment_status: Mapped[str] = mapped_column(
        String(20), default=EmploymentStatus.ACTIVE.value, server_default="active"
    )
    joining_date: Mapped[date | None]
    has_photo: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class TrainerPhoto(Base):
    """Profile photo bytes (same rules as member photos: sniffed JPEG/PNG/WebP, <= 2 MB)."""

    __tablename__ = "trainer_photos"
    __table_args__ = (
        CheckConstraint(
            "content_type IN ('image/jpeg', 'image/png', 'image/webp')", name="content_type_valid"
        ),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    trainer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trainer_profiles.id", ondelete="CASCADE"), primary_key=True
    )
    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"), index=True)
    content_type: Mapped[str] = mapped_column(String(30))
    size_bytes: Mapped[int]
    data: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class TrainerMemberStatus(StrEnum):
    ACTIVE = "active"
    ENDED = "ended"


class TrainerMember(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Which members a trainer may manage (assign plans, see progress, book sessions)."""

    __tablename__ = "trainer_members"
    __table_args__ = (
        Index(
            "uq_trainer_members_active_pair",
            "trainer_id",
            "member_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_trainer_members_gym_id_member_id", "gym_id", "member_id"),
        CheckConstraint(f"status IN ({_in(TrainerMemberStatus)})", name="status_valid"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    trainer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trainer_profiles.id", ondelete="RESTRICT")
    )
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    ended_at: Mapped[datetime | None]
    end_reason: Mapped[str | None] = mapped_column(String(300))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class TrainerAvailability(UUIDPrimaryKeyMixin, Base):
    """Weekly working hours, as wall-clock times in the gym's time zone."""

    __tablename__ = "trainer_availability"
    __table_args__ = (
        UniqueConstraint("trainer_id", "weekday", "start_time"),
        CheckConstraint("weekday BETWEEN 1 AND 7", name="weekday_range"),  # ISO: 1 = Monday
        CheckConstraint("end_time > start_time", name="end_after_start"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    trainer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trainer_profiles.id", ondelete="CASCADE"), index=True
    )
    weekday: Mapped[int]
    start_time: Mapped[time]
    end_time: Mapped[time]


class TrainerTimeOff(UUIDPrimaryKeyMixin, Base):
    """A period the trainer is unavailable (UTC instants). Overlapping periods for one
    trainer are rejected by `ex_trainer_time_off_no_overlap` (migration 0005)."""

    __tablename__ = "trainer_time_off"
    __table_args__ = (
        Index("ix_trainer_time_off_trainer_id_starts_at", "trainer_id", "starts_at"),
        CheckConstraint("ends_at > starts_at", name="ends_after_start"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    trainer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trainer_profiles.id", ondelete="CASCADE")
    )
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    reason: Mapped[str | None] = mapped_column(String(300))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class TrainerStatusEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only employment-status history (created, suspended, reactivated, ...)."""

    __tablename__ = "trainer_status_events"
    __table_args__ = (
        Index("ix_trainer_status_events_trainer_id", "trainer_id"),
        CheckConstraint(f"to_status IN ({_in(EmploymentStatus)})", name="to_status_valid"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    trainer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trainer_profiles.id", ondelete="RESTRICT")
    )
    from_status: Mapped[str | None] = mapped_column(String(20))  # NULL = profile created
    to_status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(300))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    occurred_at: Mapped[datetime] = mapped_column(default=utcnow)


# --- Exercise library -------------------------------------------------------------------------


class ExerciseCategory(StrEnum):
    CHEST = "chest"
    BACK = "back"
    SHOULDERS = "shoulders"
    ARMS = "arms"
    LEGS = "legs"
    CORE = "core"
    CARDIO = "cardio"
    FULL_BODY = "full_body"


class ExerciseType(StrEnum):
    STRENGTH = "strength"
    CARDIO = "cardio"
    MOBILITY = "mobility"
    PLYOMETRIC = "plyometric"
    STRETCHING = "stretching"
    BALANCE = "balance"


class Difficulty(StrEnum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"


class Exercise(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A library exercise. `gym_id IS NULL` = shared system exercise (read-only for gyms)."""

    __tablename__ = "exercises"
    __table_args__ = (
        Index(
            "uq_exercises_system_name_key",
            "name_key",
            unique=True,
            postgresql_where=text("gym_id IS NULL"),
        ),
        Index(
            "uq_exercises_gym_id_name_key",
            "gym_id",
            "name_key",
            unique=True,
            postgresql_where=text("gym_id IS NOT NULL"),
        ),
        Index("ix_exercises_category", "category"),
        CheckConstraint(f"category IN ({_in(ExerciseCategory)})", name="category_valid"),
        CheckConstraint(f"exercise_type IN ({_in(ExerciseType)})", name="type_valid"),
        CheckConstraint(f"difficulty IN ({_in(Difficulty)})", name="difficulty_valid"),
        CheckConstraint("name_key = lower(btrim(name))", name="name_key_consistent"),
        CheckConstraint(
            "default_sets IS NULL OR default_sets BETWEEN 1 AND 20", name="default_sets_range"
        ),
        CheckConstraint(
            "default_rest_seconds IS NULL OR default_rest_seconds BETWEEN 0 AND 900",
            name="default_rest_range",
        ),
        CheckConstraint("media_url IS NULL OR media_url LIKE 'https://%'", name="media_url_https"),
    )

    gym_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    name_key: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(20))  # muscle group
    target_muscles: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    equipment: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    exercise_type: Mapped[str] = mapped_column(String(20))
    difficulty: Mapped[str] = mapped_column(String(20))
    instructions: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    default_sets: Mapped[int | None]
    default_reps: Mapped[str | None] = mapped_column(String(20))  # e.g. "8-12"
    default_rest_seconds: Mapped[int | None]
    default_duration_seconds: Mapped[int | None]
    media_url: Mapped[str | None] = mapped_column(String(500))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


# --- Workout plans ----------------------------------------------------------------------------


class WorkoutGoal(StrEnum):
    MUSCLE_BUILDING = "muscle_building"
    WEIGHT_MANAGEMENT = "weight_management"
    STRENGTH = "strength"
    ENDURANCE = "endurance"
    GENERAL_FITNESS = "general_fitness"
    # Exercise programming to support recovery - not medical treatment (see docs/TRAINING.md).
    REHABILITATION_SUPPORT = "rehabilitation_support"


class PlanStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"


class WorkoutPlan(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A reusable plan template.

    Published content lives in immutable versions (append-only tables); `current_version` is
    the latest published version (0 = never published). The editable working copy is `draft`
    (validated JSON, see app.schemas.workout_plan.PlanContent); publishing turns it into a new
    version. `revision` increases on every draft change for optimistic concurrency.
    `goal`/`difficulty` mirror the latest published version (or the draft before the first
    publish) for list filters.
    """

    __tablename__ = "workout_plans"
    __table_args__ = (
        Index("ix_workout_plans_gym_id_status", "gym_id", "status"),
        CheckConstraint(f"status IN ({_in(PlanStatus)})", name="status_valid"),
        CheckConstraint("current_version >= 0", name="version_not_negative"),
        CheckConstraint(f"goal IN ({_in(WorkoutGoal)})", name="goal_valid"),
        CheckConstraint(f"difficulty IN ({_in(Difficulty)})", name="difficulty_valid"),
        CheckConstraint(
            "status <> 'draft' OR (current_version = 0 AND draft IS NOT NULL)",
            name="draft_status_consistent",
        ),
        CheckConstraint("status = 'draft' OR current_version >= 1", name="published_has_version"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    goal: Mapped[str] = mapped_column(String(30))
    difficulty: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft")
    current_version: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    draft: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    revision: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    owner_trainer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("trainer_profiles.id", ondelete="SET NULL")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    published_at: Mapped[datetime | None]
    archived_at: Mapped[datetime | None]


class WorkoutPlanVersion(UUIDPrimaryKeyMixin, Base):
    """Immutable snapshot of a plan's details and content. `custom_for_member_id` marks a
    private copy customised for one member's assignment (not part of the template history)."""

    __tablename__ = "workout_plan_versions"
    __table_args__ = (
        UniqueConstraint("plan_id", "version"),
        CheckConstraint(f"goal IN ({_in(WorkoutGoal)})", name="goal_valid"),
        CheckConstraint(f"difficulty IN ({_in(Difficulty)})", name="difficulty_valid"),
        CheckConstraint("duration_weeks BETWEEN 1 AND 52", name="duration_range"),
        CheckConstraint("days_per_week BETWEEN 1 AND 7", name="days_range"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workout_plans.id", ondelete="RESTRICT"))
    version: Mapped[int]
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    goal: Mapped[str] = mapped_column(String(30))
    difficulty: Mapped[str] = mapped_column(String(20))
    duration_weeks: Mapped[int]
    days_per_week: Mapped[int]
    trainer_notes: Mapped[str | None] = mapped_column(Text)
    custom_for_member_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("members.id", ondelete="RESTRICT")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class WorkoutPlanDay(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "workout_plan_days"
    __table_args__ = (
        UniqueConstraint("version_id", "day_number"),
        CheckConstraint("day_number BETWEEN 1 AND 7", name="day_range"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workout_plan_versions.id", ondelete="RESTRICT")
    )
    day_number: Mapped[int]
    title: Mapped[str] = mapped_column(String(120))
    notes: Mapped[str | None] = mapped_column(String(1000))
    is_rest_day: Mapped[bool] = mapped_column(default=False, server_default=false())


class WorkoutPlanItem(UUIDPrimaryKeyMixin, Base):
    """One exercise prescription on a plan day (exercise name snapshotted)."""

    __tablename__ = "workout_plan_items"
    __table_args__ = (
        UniqueConstraint("day_id", "position"),
        CheckConstraint("position BETWEEN 1 AND 50", name="position_range"),
        CheckConstraint("sets BETWEEN 1 AND 20", name="sets_range"),
        CheckConstraint("reps_min IS NULL OR (reps_min BETWEEN 1 AND 500)", name="reps_min_range"),
        CheckConstraint(
            "reps_max IS NULL OR (reps_min IS NOT NULL AND reps_max BETWEEN reps_min AND 500)",
            name="reps_max_range",
        ),
        CheckConstraint("load_kg IS NULL OR load_kg BETWEEN 0 AND 1000", name="load_range"),
        CheckConstraint("rest_seconds BETWEEN 0 AND 900", name="rest_range"),
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds BETWEEN 1 AND 14400",
            name="duration_range",
        ),
        CheckConstraint(
            "reps_min IS NOT NULL OR duration_seconds IS NOT NULL", name="reps_or_duration"
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    day_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workout_plan_days.id", ondelete="RESTRICT"), index=True
    )
    position: Mapped[int]
    exercise_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("exercises.id", ondelete="RESTRICT"))
    exercise_name: Mapped[str] = mapped_column(String(120))
    sets: Mapped[int]
    reps_min: Mapped[int | None]
    reps_max: Mapped[int | None]
    load_kg: Mapped[Decimal | None] = mapped_column(WEIGHT)
    rest_seconds: Mapped[int] = mapped_column(default=60, server_default=text("60"))
    duration_seconds: Mapped[int | None]
    notes: Mapped[str | None] = mapped_column(String(500))


# --- Assignments ------------------------------------------------------------------------------


class AssignmentKind(StrEnum):
    PERSONAL = "personal"  # one-to-one personal training
    GENERAL = "general"  # general programme from the gym


class AssignmentStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    ENDED = "ended"


class WorkoutAssignment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A plan version given to a member for a period. At most one open (active or paused)
    assignment per member."""

    __tablename__ = "workout_assignments"
    __table_args__ = (
        Index(
            "uq_workout_assignments_open_member",
            "member_id",
            unique=True,
            postgresql_where=text("status IN ('active', 'paused')"),
        ),
        Index("ix_workout_assignments_gym_id_member_id", "gym_id", "member_id"),
        Index("ix_workout_assignments_gym_id_trainer_id", "gym_id", "trainer_id"),
        CheckConstraint(f"status IN ({_in(AssignmentStatus)})", name="status_valid"),
        CheckConstraint(f"kind IN ({_in(AssignmentKind)})", name="kind_valid"),
        CheckConstraint("end_date >= start_date", name="dates_ordered"),
        CheckConstraint(
            "status = 'active' OR status_reason IS NOT NULL", name="inactive_has_reason"
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id", ondelete="RESTRICT"))
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workout_plans.id", ondelete="RESTRICT"))
    plan_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workout_plan_versions.id", ondelete="RESTRICT")
    )
    trainer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("trainer_profiles.id", ondelete="RESTRICT")
    )
    kind: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    status_reason: Mapped[str | None] = mapped_column(String(300))
    start_date: Mapped[date]
    end_date: Mapped[date]
    instructions: Mapped[str | None] = mapped_column(String(2000))
    assigned_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class WorkoutAssignmentEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only assignment history (assigned, paused, resumed, ended, customised, updated)."""

    __tablename__ = "workout_assignment_events"
    __table_args__ = (Index("ix_workout_assignment_events_assignment_id", "assignment_id"),)

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workout_assignments.id", ondelete="RESTRICT")
    )
    action: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(300))
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    occurred_at: Mapped[datetime] = mapped_column(default=utcnow)


# --- Workout tracking -------------------------------------------------------------------------


class WorkoutLogStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    ABANDONED = "abandoned"


class WorkoutLog(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One workout performed by a member (a plan day on a date)."""

    __tablename__ = "workout_logs"
    __table_args__ = (
        Index(
            "uq_workout_logs_one_in_progress",
            "member_id",
            unique=True,
            postgresql_where=text("status = 'in_progress'"),
        ),
        Index(
            "uq_workout_logs_day_per_date",
            "assignment_id",
            "day_id",
            "workout_date",
            unique=True,
            postgresql_where=text("status <> 'abandoned'"),
        ),
        Index(
            "ix_workout_logs_gym_id_member_id_workout_date", "gym_id", "member_id", "workout_date"
        ),
        CheckConstraint(f"status IN ({_in(WorkoutLogStatus)})", name="status_valid"),
        CheckConstraint(
            "status <> 'completed' OR completed_at IS NOT NULL", name="completed_has_time"
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id", ondelete="RESTRICT"))
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workout_assignments.id", ondelete="RESTRICT")
    )
    day_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workout_plan_days.id", ondelete="RESTRICT")
    )
    workout_date: Mapped[date]  # gym-local date
    status: Mapped[str] = mapped_column(String(15))
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    completed_at: Mapped[datetime | None]
    # The member's own notes: visible to the member and to staff allowed to manage them.
    notes: Mapped[str | None] = mapped_column(String(2000))


class ExerciseLogStatus(StrEnum):
    COMPLETED = "completed"
    SKIPPED = "skipped"


class WorkoutExerciseLog(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "workout_exercise_logs"
    __table_args__ = (
        UniqueConstraint("workout_log_id", "plan_item_id"),
        Index("ix_workout_exercise_logs_gym_id_exercise_id", "gym_id", "exercise_id"),
        CheckConstraint(
            "status IS NULL OR status IN ('completed', 'skipped')", name="status_valid"
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    workout_log_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workout_logs.id", ondelete="RESTRICT")
    )
    plan_item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workout_plan_items.id", ondelete="RESTRICT")
    )
    exercise_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("exercises.id", ondelete="RESTRICT"))
    status: Mapped[str | None] = mapped_column(String(10))  # NULL while sets are being recorded
    skip_reason: Mapped[str | None] = mapped_column(String(300))
    completed_at: Mapped[datetime | None]


class WorkoutSetLog(UUIDPrimaryKeyMixin, Base):
    """A recorded set. Re-recording the same set number updates it (no duplicates)."""

    __tablename__ = "workout_set_logs"
    __table_args__ = (
        UniqueConstraint("exercise_log_id", "set_number"),
        CheckConstraint("set_number BETWEEN 1 AND 50", name="set_number_range"),
        CheckConstraint("reps IS NULL OR reps BETWEEN 0 AND 1000", name="reps_range"),
        CheckConstraint("weight_kg IS NULL OR weight_kg BETWEEN 0 AND 1000", name="weight_range"),
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds BETWEEN 0 AND 14400",
            name="duration_range",
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    exercise_log_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workout_exercise_logs.id", ondelete="RESTRICT")
    )
    set_number: Mapped[int]
    reps: Mapped[int | None]
    weight_kg: Mapped[Decimal | None] = mapped_column(WEIGHT)
    duration_seconds: Mapped[int | None]
    recorded_at: Mapped[datetime] = mapped_column(default=utcnow)


# --- Personal training sessions ---------------------------------------------------------------


class SessionStatus(StrEnum):
    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    NO_SHOW = "no_show"  # the member did not attend


class TrainingSession(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "training_sessions"
    __table_args__ = (
        Index("ix_training_sessions_gym_id_starts_at", "gym_id", "starts_at"),
        Index("ix_training_sessions_trainer_id_starts_at", "trainer_id", "starts_at"),
        Index("ix_training_sessions_member_id_starts_at", "member_id", "starts_at"),
        CheckConstraint(f"status IN ({_in(SessionStatus)})", name="status_valid"),
        CheckConstraint("ends_at > starts_at", name="ends_after_start"),
        CheckConstraint(
            "ends_at - starts_at BETWEEN interval '15 minutes' AND interval '4 hours'",
            name="duration_range",
        ),
        CheckConstraint(
            "status <> 'cancelled' OR cancel_reason IS NOT NULL", name="cancel_has_reason"
        ),
        CheckConstraint(
            "NOT outside_availability OR override_reason IS NOT NULL",
            name="override_has_reason",
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    trainer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trainer_profiles.id", ondelete="RESTRICT")
    )
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id", ondelete="RESTRICT"))
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(15), default="scheduled", server_default="scheduled")
    notes: Mapped[str | None] = mapped_column(String(1000))
    outside_availability: Mapped[bool] = mapped_column(default=False, server_default=false())
    override_reason: Mapped[str | None] = mapped_column(String(300))
    cancel_reason: Mapped[str | None] = mapped_column(String(300))
    cancelled_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    # Sessions booked by staff are confirmed at once; member bookings (and member reschedules)
    # wait for the trainer or staff to confirm them.
    confirmed_at: Mapped[datetime | None]
    confirmed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class TrainingSessionEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only session history (booked, rescheduled, cancelled, completed, no_show)."""

    __tablename__ = "training_session_events"
    __table_args__ = (Index("ix_training_session_events_session_id", "session_id"),)

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("training_sessions.id", ondelete="RESTRICT")
    )
    action: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(300))
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    occurred_at: Mapped[datetime] = mapped_column(default=utcnow)
