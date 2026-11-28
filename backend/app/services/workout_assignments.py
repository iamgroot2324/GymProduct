"""Member workout assignments (Milestone 5): give a member one published plan version for a
period, then pause, resume or end it. History is append-only (workout_assignment_events).

Rules
* Only published versions can be assigned, and the assignment stores that version's id, so
  publishing a newer version never changes what a member was given.
* Member, plan and trainer must belong to the caller's gym (looked up with the gym filter; RLS
  enforces it again). A member has at most one open (active or paused) assignment
  (`uq_workout_assignments_open_member`), which also makes concurrent creation safe.
* A trainer on an assignment must be active and currently linked to the member.
* Owners/managers manage every assignment. Trainers create assignments only for members linked
  to them (as the trainer) and manage only assignments where they are the trainer; they can see
  assignments of their linked members. Members see only their own (separate endpoints).
* Status changes lock the row, so concurrent pause/resume/end requests are serialised and the
  loser gets a 409 for an invalid transition.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, UnprocessableError
from app.core.rbac import GymRole, Permission
from app.db.base import utcnow
from app.db.errors import violates_constraint
from app.models import (
    AssignmentKind,
    AssignmentStatus,
    AuditAction,
    EmploymentStatus,
    Member,
    MemberStatus,
    PlanStatus,
    TrainerMember,
    TrainerMemberStatus,
    TrainerProfile,
    User,
    WorkoutAssignment,
    WorkoutAssignmentEvent,
    WorkoutPlan,
    WorkoutPlanVersion,
)
from app.services import notify
from app.services.audit import record_audit_event
from app.services.members import get_member, gym_today
from app.services.tenancy import GymContext
from app.services.trainers import own_trainer_profile, trainer_manages_member

OPEN = (AssignmentStatus.ACTIVE.value, AssignmentStatus.PAUSED.value)


# --- Access ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Actor:
    ctx: GymContext
    trainer: TrainerProfile | None

    @property
    def is_trainer(self) -> bool:
        return self.ctx.role is GymRole.TRAINER

    @property
    def active_trainer(self) -> TrainerProfile | None:
        if self.trainer and self.trainer.employment_status == EmploymentStatus.ACTIVE.value:
            return self.trainer
        return None

    def can_manage(self, assignment: WorkoutAssignment) -> bool:
        if Permission.WORKOUTS_MANAGE not in self.ctx.permissions:
            return False
        if not self.is_trainer:
            return True
        trainer = self.active_trainer
        return trainer is not None and assignment.trainer_id == trainer.id


async def actor_for(db: AsyncSession, ctx: GymContext) -> Actor:
    return Actor(ctx=ctx, trainer=await own_trainer_profile(db, ctx))


def _linked_member_ids(trainer_id: uuid.UUID) -> Any:
    return select(TrainerMember.member_id).where(
        TrainerMember.trainer_id == trainer_id,
        TrainerMember.status == TrainerMemberStatus.ACTIVE.value,
    )


def _visibility(actor: Actor) -> list[Any]:
    """Extra conditions limiting what a trainer may see."""
    if not actor.is_trainer:
        return []
    if actor.trainer is None:
        return [WorkoutAssignment.id.is_(None)]  # sees nothing
    return [
        or_(
            WorkoutAssignment.trainer_id == actor.trainer.id,
            WorkoutAssignment.member_id.in_(_linked_member_ids(actor.trainer.id)),
        )
    ]


# --- Queries --------------------------------------------------------------------------------

Row = tuple[WorkoutAssignment, Member, WorkoutPlan, WorkoutPlanVersion, TrainerProfile | None]


def _base_select() -> Any:
    return (
        select(WorkoutAssignment, Member, WorkoutPlan, WorkoutPlanVersion, TrainerProfile)
        .join(Member, Member.id == WorkoutAssignment.member_id)
        .join(WorkoutPlan, WorkoutPlan.id == WorkoutAssignment.plan_id)
        .join(WorkoutPlanVersion, WorkoutPlanVersion.id == WorkoutAssignment.plan_version_id)
        .outerjoin(TrainerProfile, TrainerProfile.id == WorkoutAssignment.trainer_id)
    )


@dataclass(frozen=True, slots=True)
class AssignmentQuery:
    member_id: uuid.UUID | None = None
    trainer_id: uuid.UUID | None = None
    plan_id: uuid.UUID | None = None
    status: str | None = None  # active | paused | ended | open
    limit: int = 50
    offset: int = 0


async def list_assignments(
    db: AsyncSession, *, actor: Actor, query: AssignmentQuery
) -> tuple[list[Row], int]:
    conditions: list[Any] = [WorkoutAssignment.gym_id == actor.ctx.gym.id, *_visibility(actor)]
    if query.member_id:
        conditions.append(WorkoutAssignment.member_id == query.member_id)
    if query.trainer_id:
        conditions.append(WorkoutAssignment.trainer_id == query.trainer_id)
    if query.plan_id:
        conditions.append(WorkoutAssignment.plan_id == query.plan_id)
    if query.status == "open":
        conditions.append(WorkoutAssignment.status.in_(OPEN))
    elif query.status:
        conditions.append(WorkoutAssignment.status == query.status)
    total = await db.scalar(select(func.count()).select_from(WorkoutAssignment).where(*conditions))
    rows = await db.execute(
        _base_select()
        .where(*conditions)
        .order_by(WorkoutAssignment.created_at.desc(), WorkoutAssignment.id)
        .limit(query.limit)
        .offset(query.offset)
    )
    return [tuple(r) for r in rows], int(total or 0)


async def get_row(
    db: AsyncSession, *, actor: Actor, assignment_id: uuid.UUID, member_id: uuid.UUID | None = None
) -> Row:
    conditions: list[Any] = [
        WorkoutAssignment.id == assignment_id,
        WorkoutAssignment.gym_id == actor.ctx.gym.id,
    ]
    if member_id is not None:  # member self-service: only their own
        conditions.append(WorkoutAssignment.member_id == member_id)
    else:
        conditions.extend(_visibility(actor))
    row = (await db.execute(_base_select().where(*conditions))).first()
    if row is None:
        raise NotFoundError("Workout assignment not found.", code="assignment_not_found")
    return tuple(row)


async def history(
    db: AsyncSession, *, assignment_id: uuid.UUID
) -> list[tuple[WorkoutAssignmentEvent, User | None]]:
    rows = await db.execute(
        select(WorkoutAssignmentEvent, User)
        .outerjoin(User, User.id == WorkoutAssignmentEvent.actor_user_id)
        .where(WorkoutAssignmentEvent.assignment_id == assignment_id)
        .order_by(WorkoutAssignmentEvent.occurred_at.desc(), WorkoutAssignmentEvent.id)
    )
    return [(e, u) for e, u in rows]


# --- Create ---------------------------------------------------------------------------------


def _event(
    db: AsyncSession,
    assignment: WorkoutAssignment,
    *,
    action: str,
    reason: str | None,
    actor_user_id: uuid.UUID,
    details: dict[str, Any] | None = None,
) -> None:
    db.add(
        WorkoutAssignmentEvent(
            id=uuid.uuid4(),
            gym_id=assignment.gym_id,
            assignment_id=assignment.id,
            action=action,
            reason=reason,
            details=details or {},
            actor_user_id=actor_user_id,
            occurred_at=utcnow(),
        )
    )


def _open_conflict() -> ConflictError:
    return ConflictError(
        "This member already has an active or paused workout assignment. End it first.",
        code="assignment_exists",
    )


async def create_assignment(
    db: AsyncSession, *, ctx: GymContext, data: dict[str, Any], meta: RequestMeta
) -> WorkoutAssignment:
    actor = await actor_for(db, ctx)
    member = await get_member(db, ctx=ctx, member_id=data["member_id"])
    if member.status != MemberStatus.ACTIVE.value:
        raise ConflictError(
            "Only active members can be given a workout plan.", code="member_not_active"
        )

    plan = await db.scalar(
        select(WorkoutPlan).where(
            WorkoutPlan.id == data["plan_id"], WorkoutPlan.gym_id == ctx.gym.id
        )
    )
    if plan is None:
        raise NotFoundError("Workout plan not found.", code="workout_plan_not_found")
    if plan.status != PlanStatus.PUBLISHED.value or plan.current_version < 1:
        raise ConflictError(
            "Only published plans can be assigned (drafts and archived plans cannot).",
            code="plan_not_published",
        )
    number = data.get("version") or plan.current_version
    version = await db.scalar(
        select(WorkoutPlanVersion).where(
            WorkoutPlanVersion.plan_id == plan.id,
            WorkoutPlanVersion.version == number,
            WorkoutPlanVersion.custom_for_member_id.is_(None),
        )
    )
    if version is None:
        raise NotFoundError(
            "That plan version has not been published.", code="plan_version_not_found"
        )

    trainer_id: uuid.UUID | None = data.get("trainer_id")
    if actor.is_trainer:
        own = actor.active_trainer
        if own is None:
            raise PermissionDeniedError(
                "An active trainer profile is required to assign workout plans.",
                code="trainer_profile_required",
            )
        if trainer_id is not None and trainer_id != own.id:
            raise PermissionDeniedError(
                "Trainers can only assign plans as themselves.", code="insufficient_permissions"
            )
        trainer_id = own.id
    if data["kind"] == AssignmentKind.PERSONAL.value and trainer_id is None:
        raise UnprocessableError(
            "Personal training assignments need a trainer.", code="trainer_required"
        )
    if trainer_id is not None:
        trainer = await db.scalar(
            select(TrainerProfile).where(
                TrainerProfile.id == trainer_id, TrainerProfile.gym_id == ctx.gym.id
            )
        )
        if trainer is None:
            raise NotFoundError("Trainer not found.", code="trainer_not_found")
        if trainer.employment_status != EmploymentStatus.ACTIVE.value:
            raise ConflictError("The trainer is not active.", code="trainer_not_active")
        if not await trainer_manages_member(
            db, gym_id=ctx.gym.id, trainer_id=trainer.id, member_id=member.id
        ):
            raise PermissionDeniedError(
                "This member is not assigned to the trainer. "
                "Link them on the trainer's page first.",
                code="member_not_linked_to_trainer",
            )

    start = data.get("start_date") or gym_today(ctx.gym)
    end = data.get("end_date") or start + timedelta(days=version.duration_weeks * 7 - 1)
    if end < start:
        raise UnprocessableError("end_date must not be before start_date.", code="invalid_dates")

    existing = await db.scalar(
        select(WorkoutAssignment.id).where(
            WorkoutAssignment.member_id == member.id, WorkoutAssignment.status.in_(OPEN)
        )
    )
    if existing is not None:
        raise _open_conflict()

    assignment = WorkoutAssignment(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        member_id=member.id,
        plan_id=plan.id,
        plan_version_id=version.id,
        trainer_id=trainer_id,
        kind=data["kind"],
        status=AssignmentStatus.ACTIVE.value,
        start_date=start,
        end_date=end,
        instructions=data.get("instructions"),
        assigned_by_user_id=ctx.user.id,
    )
    db.add(assignment)
    try:
        await db.flush()  # events reference the assignment; also surfaces a concurrent duplicate
    except IntegrityError as exc:
        await db.rollback()
        if violates_constraint(exc, "uq_workout_assignments_open_member"):
            raise _open_conflict() from exc
        raise
    details = {
        "plan_id": str(plan.id),
        "version": version.version,
        "trainer_id": str(trainer_id) if trainer_id else None,
    }
    _event(
        db, assignment, action="assigned", reason=None, actor_user_id=ctx.user.id, details=details
    )
    record_audit_event(
        db,
        action=AuditAction.WORKOUT_ASSIGNED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="workout_assignment",
        target_id=assignment.id,
        details={**details, "member_id": str(member.id)},
    )
    await notify.publish(db, ctx.gym.id, await notify.assignment_notes(db, assignment, version))
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if violates_constraint(exc, "uq_workout_assignments_open_member"):
            raise _open_conflict() from exc
        raise
    return assignment


# --- Status changes -------------------------------------------------------------------------

TRANSITIONS: dict[str, tuple[set[str], str]] = {
    "pause": ({AssignmentStatus.ACTIVE.value}, AssignmentStatus.PAUSED.value),
    "resume": ({AssignmentStatus.PAUSED.value}, AssignmentStatus.ACTIVE.value),
    "end": (
        {AssignmentStatus.ACTIVE.value, AssignmentStatus.PAUSED.value},
        AssignmentStatus.ENDED.value,
    ),
}
EVENT_NAMES = {"pause": "paused", "resume": "resumed", "end": "ended"}


async def change_status(
    db: AsyncSession,
    *,
    ctx: GymContext,
    assignment_id: uuid.UUID,
    action: str,
    reason: str | None,
    meta: RequestMeta,
) -> WorkoutAssignment:
    actor = await actor_for(db, ctx)
    assignment = await db.scalar(
        select(WorkoutAssignment)
        .where(
            WorkoutAssignment.id == assignment_id,
            WorkoutAssignment.gym_id == ctx.gym.id,
            *_visibility(actor),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if assignment is None:
        raise NotFoundError("Workout assignment not found.", code="assignment_not_found")
    if not actor.can_manage(assignment):
        raise PermissionDeniedError(
            "Only the assignment's trainer or a manager can change it.",
            code="insufficient_permissions",
        )
    allowed_from, target = TRANSITIONS[action]
    if assignment.status not in allowed_from:
        raise ConflictError(
            f"An assignment that is {assignment.status} cannot be {EVENT_NAMES[action]}.",
            code="invalid_assignment_transition",
        )
    previous = assignment.status
    assignment.status = target
    # The database requires a reason whenever the assignment is not active.
    assignment.status_reason = None if target == AssignmentStatus.ACTIVE.value else reason
    _event(
        db,
        assignment,
        action=EVENT_NAMES[action],
        reason=reason,
        actor_user_id=ctx.user.id,
        details={"from": previous, "to": target},
    )
    record_audit_event(
        db,
        action=AuditAction.WORKOUT_ASSIGNMENT_CHANGED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="workout_assignment",
        target_id=assignment.id,
        details={"from": previous, "to": target, "reason": reason},
    )
    await db.commit()
    return assignment
