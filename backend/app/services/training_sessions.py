"""Personal-training sessions (Milestone 5): booking, availability, confirmation,
rescheduling, cancellation, attendance outcome and manager overrides.

Time handling
* Sessions are stored as UTC instants. Trainer availability is wall-clock time in the gym's
  IANA time zone, so a booking is checked by converting it to gym-local time (zoneinfo handles
  daylight-saving changes). A session must fit inside one availability slot on one local day.
* Slot suggestions skip local times that do not exist (spring-forward gap).

Integrity
* Overlaps are rejected by the EXCLUDE constraints of migration 0005 for the trainer and for the
  member (non-cancelled sessions, half-open ranges so back-to-back is allowed). The service
  checks first for a clear message, and maps a constraint violation from a concurrent booking
  to the same 409 - an override never bypasses this.
* Availability and time off are re-checked on every booking and reschedule, not only when slots
  are listed. Only owners/managers (`sessions:override`) may book outside them, with a reason
  that is stored on the session and written to the audit log.
* History is never overwritten: status changes and reschedules add append-only events
  (previous times are kept in the event), and cancelled sessions stay as rows.

Gym rules (constants below): members book at most MEMBER_BOOKING_HORIZON ahead and may cancel
or reschedule up to MEMBER_CHANGE_CUTOFF before the start; member bookings and member
reschedules wait for confirmation by the trainer or staff.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, UnprocessableError
from app.core.rbac import GymRole, Permission
from app.db.base import utcnow
from app.db.errors import violates_constraint
from app.models import (
    AuditAction,
    EmploymentStatus,
    Member,
    MemberStatus,
    SessionStatus,
    TrainerAvailability,
    TrainerProfile,
    TrainerTimeOff,
    TrainingSession,
    TrainingSessionEvent,
    User,
)
from app.services import notify
from app.services.attendance import evaluate_eligibility
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext
from app.services.trainers import own_trainer_profile, trainer_manages_member

MEMBER_CHANGE_CUTOFF = timedelta(hours=2)
MEMBER_BOOKING_HORIZON = timedelta(days=60)
SCHEDULED = SessionStatus.SCHEDULED.value


# --- Access ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Actor:
    ctx: GymContext
    trainer: TrainerProfile | None

    @property
    def is_trainer(self) -> bool:
        return self.ctx.role is GymRole.TRAINER

    @property
    def can_override(self) -> bool:
        return Permission.SESSIONS_OVERRIDE in self.ctx.permissions

    def can_manage(self, session: TrainingSession) -> bool:
        if Permission.SESSIONS_MANAGE not in self.ctx.permissions:
            return False
        if not self.is_trainer:
            return True
        return (
            self.trainer is not None
            and self.trainer.employment_status == EmploymentStatus.ACTIVE.value
            and session.trainer_id == self.trainer.id
        )


async def actor_for(db: AsyncSession, ctx: GymContext) -> Actor:
    return Actor(ctx=ctx, trainer=await own_trainer_profile(db, ctx))


def _visibility(actor: Actor) -> list[Any]:
    if not actor.is_trainer:
        return []
    if actor.trainer is None:
        return [TrainingSession.id.is_(None)]
    return [TrainingSession.trainer_id == actor.trainer.id]


# --- Validation helpers ---------------------------------------------------------------------


async def bookable_trainer(
    db: AsyncSession, ctx: GymContext, trainer_id: uuid.UUID
) -> TrainerProfile:
    trainer = await db.scalar(
        select(TrainerProfile).where(
            TrainerProfile.id == trainer_id, TrainerProfile.gym_id == ctx.gym.id
        )
    )
    if trainer is None:
        raise NotFoundError("Trainer not found.", code="trainer_not_found")
    if trainer.employment_status != EmploymentStatus.ACTIVE.value:
        raise ConflictError("This trainer is not taking bookings.", code="trainer_not_active")
    return trainer


async def require_membership(db: AsyncSession, ctx: GymContext, member: Member) -> None:
    if member.status != MemberStatus.ACTIVE.value:
        raise ConflictError("The member is not active.", code="member_not_active")
    eligibility = await evaluate_eligibility(db, ctx=ctx, member=member)
    if eligibility.membership_status not in ("active", "grace"):
        raise ConflictError(
            "An active gym membership is required to book personal training.",
            code="membership_required",
        )


def _check_future(starts_at: datetime) -> None:
    if starts_at <= utcnow():
        raise UnprocessableError("Sessions cannot be booked in the past.", code="session_in_past")


async def availability_problem(
    db: AsyncSession, ctx: GymContext, trainer_id: uuid.UUID, starts_at: datetime, ends_at: datetime
) -> str | None:
    """None if the session fits the trainer's working hours and avoids time off."""
    tz = ZoneInfo(ctx.gym.timezone)
    local_start, local_end = starts_at.astimezone(tz), ends_at.astimezone(tz)
    if local_start.date() != local_end.date():
        return "outside_hours"
    slots = await db.scalars(
        select(TrainerAvailability).where(
            TrainerAvailability.trainer_id == trainer_id,
            TrainerAvailability.weekday == local_start.isoweekday(),
        )
    )
    if not any(
        slot.start_time <= local_start.time() and local_end.time() <= slot.end_time
        for slot in slots
    ):
        return "outside_hours"
    away = await db.scalar(
        select(TrainerTimeOff.id)
        .where(
            TrainerTimeOff.trainer_id == trainer_id,
            TrainerTimeOff.starts_at < ends_at,
            TrainerTimeOff.ends_at > starts_at,
        )
        .limit(1)
    )
    return "time_off" if away is not None else None


PROBLEM_MESSAGES = {
    "outside_hours": "The trainer is not working at that time.",
    "time_off": "The trainer is unavailable (time off) at that time.",
}


async def _check_overlaps(
    db: AsyncSession,
    trainer_id: uuid.UUID,
    member_id: uuid.UUID,
    starts_at: datetime,
    ends_at: datetime,
    exclude: uuid.UUID | None = None,
) -> None:
    def busy(column: Any, value: uuid.UUID) -> Any:
        stmt = select(TrainingSession.id).where(
            column == value,
            TrainingSession.status != SessionStatus.CANCELLED.value,
            TrainingSession.starts_at < ends_at,
            TrainingSession.ends_at > starts_at,
        )
        if exclude is not None:
            stmt = stmt.where(TrainingSession.id != exclude)
        return stmt.limit(1)

    if await db.scalar(busy(TrainingSession.trainer_id, trainer_id)) is not None:
        raise _trainer_busy()
    if await db.scalar(busy(TrainingSession.member_id, member_id)) is not None:
        raise _member_busy()


def _trainer_busy() -> ConflictError:
    return ConflictError("The trainer already has a session at that time.", code="trainer_busy")


def _member_busy() -> ConflictError:
    return ConflictError("The member already has a session at that time.", code="member_busy")


async def _commit(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError as exc:  # a concurrent booking won the slot
        await db.rollback()
        if violates_constraint(exc, "ex_training_sessions_trainer_no_overlap"):
            raise _trainer_busy() from exc
        if violates_constraint(exc, "ex_training_sessions_member_no_overlap"):
            raise _member_busy() from exc
        raise


def _event(
    db: AsyncSession,
    session: TrainingSession,
    *,
    action: str,
    actor_user_id: uuid.UUID,
    reason: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    db.add(
        TrainingSessionEvent(
            id=uuid.uuid4(),
            gym_id=session.gym_id,
            session_id=session.id,
            action=action,
            reason=reason,
            details=details or {},
            actor_user_id=actor_user_id,
            occurred_at=utcnow(),
        )
    )


async def _resolve_availability(
    db: AsyncSession,
    actor: Actor,
    trainer_id: uuid.UUID,
    starts_at: datetime,
    ends_at: datetime,
    override_reason: str | None,
) -> str | None:
    """Returns the problem that was overridden (or None). Raises if not allowed."""
    problem = await availability_problem(db, actor.ctx, trainer_id, starts_at, ends_at)
    if override_reason is not None and not actor.can_override:
        raise PermissionDeniedError(
            "Only owners and managers can override trainer availability.",
            code="insufficient_permissions",
        )
    if problem is None:
        return None
    if override_reason is None:
        raise ConflictError(
            PROBLEM_MESSAGES[problem],
            code="trainer_unavailable",
            details=[{"field": "starts_at", "message": problem}],
        )
    return problem


def _audit_override(
    db: AsyncSession,
    actor: Actor,
    session: TrainingSession,
    problem: str,
    reason: str,
    meta: RequestMeta,
) -> None:
    record_audit_event(
        db,
        action=AuditAction.SESSION_AVAILABILITY_OVERRIDDEN,
        meta=meta,
        actor_user_id=actor.ctx.user.id,
        gym_id=actor.ctx.gym.id,
        target_type="training_session",
        target_id=session.id,
        details={
            "problem": problem,
            "reason": reason,
            "starts_at": session.starts_at.isoformat(),
            "trainer_id": str(session.trainer_id),
        },
    )


# --- Booking --------------------------------------------------------------------------------


async def book(
    db: AsyncSession,
    *,
    ctx: GymContext,
    trainer_id: uuid.UUID,
    member: Member,
    starts_at: datetime,
    duration_minutes: int,
    notes: str | None,
    override_reason: str | None,
    by_member: bool,
    meta: RequestMeta,
) -> TrainingSession:
    actor = await actor_for(db, ctx)
    trainer = await bookable_trainer(db, ctx, trainer_id)
    if not by_member and actor.is_trainer:
        # The trainer was checked to be active above; trainers book only as themselves.
        if actor.trainer is None or actor.trainer.id != trainer.id:
            raise PermissionDeniedError(
                "Trainers can only book their own sessions.", code="insufficient_permissions"
            )
        if not await trainer_manages_member(
            db, gym_id=ctx.gym.id, trainer_id=trainer.id, member_id=member.id
        ):
            raise PermissionDeniedError(
                "This member is not assigned to you.", code="member_not_linked_to_trainer"
            )
    await require_membership(db, ctx, member)
    _check_future(starts_at)
    if by_member and starts_at > utcnow() + MEMBER_BOOKING_HORIZON:
        raise UnprocessableError(
            f"Sessions can be booked at most {MEMBER_BOOKING_HORIZON.days} days ahead.",
            code="booking_too_far_ahead",
        )
    ends_at = starts_at + timedelta(minutes=duration_minutes)
    overridden = await _resolve_availability(
        db, actor, trainer.id, starts_at, ends_at, override_reason
    )
    await _check_overlaps(db, trainer.id, member.id, starts_at, ends_at)
    now = utcnow()
    session = TrainingSession(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        trainer_id=trainer.id,
        member_id=member.id,
        starts_at=starts_at,
        ends_at=ends_at,
        status=SCHEDULED,
        notes=notes,
        outside_availability=overridden is not None,
        override_reason=override_reason if overridden else None,
        confirmed_at=None if by_member else now,
        confirmed_by_user_id=None if by_member else ctx.user.id,
        created_by_user_id=ctx.user.id,
    )
    db.add(session)
    try:
        await db.flush()  # events reference the session; surfaces a concurrent overlap early
    except IntegrityError as exc:
        await db.rollback()
        if violates_constraint(exc, "ex_training_sessions_trainer_no_overlap"):
            raise _trainer_busy() from exc
        if violates_constraint(exc, "ex_training_sessions_member_no_overlap"):
            raise _member_busy() from exc
        raise
    _event(
        db,
        session,
        action="booked",
        actor_user_id=ctx.user.id,
        details={
            "by": "member" if by_member else ctx.role.value,
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
        },
    )
    record_audit_event(
        db,
        action=AuditAction.SESSION_BOOKED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="training_session",
        target_id=session.id,
        details={
            "trainer_id": str(trainer.id),
            "member_id": str(member.id),
            "starts_at": starts_at.isoformat(),
            "by_member": by_member,
        },
    )
    if overridden and override_reason:
        _audit_override(db, actor, session, overridden, override_reason, meta)
    await _notify(db, ctx, session, "booked", by_member=by_member)
    await _commit(db)
    return session


async def _notify(
    db: AsyncSession,
    ctx: GymContext,
    session: TrainingSession,
    event: str,
    *,
    by_member: bool,
    reason: str | None = None,
) -> None:
    notes = await notify.session_notes(
        db,
        ctx.gym,
        session,
        event,
        by_member=by_member,
        by_trainer_user_id=ctx.user.id,
        reason=reason,
    )
    await notify.publish(db, ctx.gym.id, notes)


# --- Loading --------------------------------------------------------------------------------

Row = tuple[TrainingSession, TrainerProfile, Member]


def _select() -> Any:
    return (
        select(TrainingSession, TrainerProfile, Member)
        .join(TrainerProfile, TrainerProfile.id == TrainingSession.trainer_id)
        .join(Member, Member.id == TrainingSession.member_id)
    )


async def get_row(
    db: AsyncSession, *, actor: Actor, session_id: uuid.UUID, member_id: uuid.UUID | None = None
) -> Row:
    conditions: list[Any] = [
        TrainingSession.id == session_id,
        TrainingSession.gym_id == actor.ctx.gym.id,
    ]
    if member_id is not None:
        conditions.append(TrainingSession.member_id == member_id)
    else:
        conditions.extend(_visibility(actor))
    row = (await db.execute(_select().where(*conditions))).first()
    if row is None:
        raise NotFoundError("Session not found.", code="session_not_found")
    return row[0], row[1], row[2]


@dataclass(frozen=True, slots=True)
class SessionQuery:
    trainer_id: uuid.UUID | None = None
    member_id: uuid.UUID | None = None
    status: str | None = None
    when: str = "all"  # upcoming | past | all
    date_from: datetime | None = None
    date_to: datetime | None = None
    limit: int = 50
    offset: int = 0


async def list_sessions(
    db: AsyncSession, *, actor: Actor, query: SessionQuery, own_member_id: uuid.UUID | None = None
) -> tuple[list[Row], int]:
    conditions: list[Any] = [TrainingSession.gym_id == actor.ctx.gym.id]
    if own_member_id is not None:
        conditions.append(TrainingSession.member_id == own_member_id)
    else:
        conditions.extend(_visibility(actor))
    if query.trainer_id:
        conditions.append(TrainingSession.trainer_id == query.trainer_id)
    if query.member_id:
        conditions.append(TrainingSession.member_id == query.member_id)
    if query.status:
        conditions.append(TrainingSession.status == query.status)
    now = utcnow()
    if query.when == "upcoming":
        conditions.append(TrainingSession.ends_at > now)
    elif query.when == "past":
        conditions.append(TrainingSession.ends_at <= now)
    if query.date_from:
        conditions.append(TrainingSession.starts_at >= query.date_from)
    if query.date_to:
        conditions.append(TrainingSession.starts_at < query.date_to)
    order = (
        TrainingSession.starts_at.desc()
        if query.when == "past"
        else TrainingSession.starts_at.asc()
    )
    total = await db.scalar(select(func.count()).select_from(TrainingSession).where(*conditions))
    rows = await db.execute(
        _select()
        .where(*conditions)
        .order_by(order, TrainingSession.id)
        .limit(query.limit)
        .offset(query.offset)
    )
    return [(a, b, c) for a, b, c in rows], int(total or 0)


async def history(
    db: AsyncSession, session_id: uuid.UUID
) -> list[tuple[TrainingSessionEvent, User | None]]:
    rows = await db.execute(
        select(TrainingSessionEvent, User)
        .outerjoin(User, User.id == TrainingSessionEvent.actor_user_id)
        .where(TrainingSessionEvent.session_id == session_id)
        .order_by(TrainingSessionEvent.occurred_at.desc(), TrainingSessionEvent.id)
    )
    return [(e, u) for e, u in rows]


# --- Changes --------------------------------------------------------------------------------


async def _locked(
    db: AsyncSession, actor: Actor, session_id: uuid.UUID, member_id: uuid.UUID | None
) -> TrainingSession:
    conditions: list[Any] = [
        TrainingSession.id == session_id,
        TrainingSession.gym_id == actor.ctx.gym.id,
    ]
    if member_id is not None:
        conditions.append(TrainingSession.member_id == member_id)
    else:
        conditions.extend(_visibility(actor))
    session = await db.scalar(
        select(TrainingSession)
        .where(*conditions)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if session is None:
        raise NotFoundError("Session not found.", code="session_not_found")
    if member_id is None and not actor.can_manage(session):
        raise PermissionDeniedError(
            "You cannot change this session.", code="insufficient_permissions"
        )
    return session


def _require_scheduled(session: TrainingSession) -> None:
    if session.status != SCHEDULED:
        raise ConflictError(f"This session is {session.status}.", code="session_not_scheduled")


def _member_window(session: TrainingSession) -> None:
    if session.starts_at - utcnow() < MEMBER_CHANGE_CUTOFF:
        hours = int(MEMBER_CHANGE_CUTOFF.total_seconds() // 3600)
        raise ConflictError(
            f"Sessions can be changed up to {hours} hours before they start. "
            "Please contact the gym.",
            code="change_window_closed",
        )


def member_can_change(session: TrainingSession) -> bool:
    return session.status == SCHEDULED and session.starts_at - utcnow() >= MEMBER_CHANGE_CUTOFF


async def confirm(
    db: AsyncSession, *, ctx: GymContext, session_id: uuid.UUID, meta: RequestMeta
) -> TrainingSession:
    actor = await actor_for(db, ctx)
    session = await _locked(db, actor, session_id, None)
    _require_scheduled(session)
    if session.confirmed_at is not None:
        raise ConflictError("This session is already confirmed.", code="session_already_confirmed")
    session.confirmed_at = utcnow()
    session.confirmed_by_user_id = ctx.user.id
    _event(db, session, action="confirmed", actor_user_id=ctx.user.id)
    _audit_change(db, ctx, session, "confirmed", None, meta)
    await _notify(db, ctx, session, "confirmed", by_member=False)
    await db.commit()
    return session


def _audit_change(
    db: AsyncSession,
    ctx: GymContext,
    session: TrainingSession,
    change: str,
    reason: str | None,
    meta: RequestMeta,
    extra: dict[str, Any] | None = None,
) -> None:
    record_audit_event(
        db,
        action=AuditAction.SESSION_CHANGED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="training_session",
        target_id=session.id,
        details={"change": change, "reason": reason, **(extra or {})},
    )


async def cancel(
    db: AsyncSession,
    *,
    ctx: GymContext,
    session_id: uuid.UUID,
    reason: str,
    member_id: uuid.UUID | None,
    meta: RequestMeta,
) -> TrainingSession:
    actor = await actor_for(db, ctx)
    session = await _locked(db, actor, session_id, member_id)
    _require_scheduled(session)
    if member_id is not None:
        _member_window(session)
    session.status = SessionStatus.CANCELLED.value
    session.cancel_reason = reason
    session.cancelled_at = utcnow()
    by = "member" if member_id is not None else ctx.role.value
    _event(
        db,
        session,
        action="cancelled",
        actor_user_id=ctx.user.id,
        reason=reason,
        details={"by": by},
    )
    _audit_change(db, ctx, session, "cancelled", reason, meta, {"by": by})
    await _notify(db, ctx, session, "cancelled", by_member=member_id is not None, reason=reason)
    await db.commit()
    return session


async def reschedule(
    db: AsyncSession,
    *,
    ctx: GymContext,
    session_id: uuid.UUID,
    starts_at: datetime,
    duration_minutes: int,
    reason: str | None,
    override_reason: str | None,
    member_id: uuid.UUID | None,
    meta: RequestMeta,
) -> TrainingSession:
    actor = await actor_for(db, ctx)
    session = await _locked(db, actor, session_id, member_id)
    _require_scheduled(session)
    by_member = member_id is not None
    if by_member:
        _member_window(session)
    _check_future(starts_at)
    if by_member and starts_at > utcnow() + MEMBER_BOOKING_HORIZON:
        raise UnprocessableError("That date is too far ahead.", code="booking_too_far_ahead")
    trainer = await bookable_trainer(db, ctx, session.trainer_id)
    ends_at = starts_at + timedelta(minutes=duration_minutes)
    overridden = await _resolve_availability(
        db, actor, trainer.id, starts_at, ends_at, None if by_member else override_reason
    )
    await _check_overlaps(db, trainer.id, session.member_id, starts_at, ends_at, exclude=session.id)
    previous = {
        "from_starts_at": session.starts_at.isoformat(),
        "from_ends_at": session.ends_at.isoformat(),
    }
    session.starts_at, session.ends_at = starts_at, ends_at
    session.outside_availability = overridden is not None
    session.override_reason = override_reason if overridden else None
    if by_member:  # a member's change needs confirming again
        session.confirmed_at = None
        session.confirmed_by_user_id = None
    else:
        session.confirmed_at = utcnow()
        session.confirmed_by_user_id = ctx.user.id
    details = {
        **previous,
        "to_starts_at": starts_at.isoformat(),
        "to_ends_at": ends_at.isoformat(),
        "by": "member" if by_member else ctx.role.value,
    }
    _event(
        db, session, action="rescheduled", actor_user_id=ctx.user.id, reason=reason, details=details
    )
    _audit_change(db, ctx, session, "rescheduled", reason, meta, details)
    if overridden and override_reason:
        _audit_override(db, actor, session, overridden, override_reason, meta)
    await _notify(db, ctx, session, "rescheduled", by_member=by_member)
    await _commit(db)
    return session


async def record_outcome(
    db: AsyncSession,
    *,
    ctx: GymContext,
    session_id: uuid.UUID,
    outcome: SessionStatus,
    notes: str | None,
    meta: RequestMeta,
) -> TrainingSession:
    actor = await actor_for(db, ctx)
    session = await _locked(db, actor, session_id, None)
    _require_scheduled(session)
    if session.starts_at > utcnow():
        raise ConflictError("The session has not started yet.", code="session_not_started")
    session.status = outcome.value
    if outcome is SessionStatus.COMPLETED:
        session.completed_at = utcnow()
    action = "completed" if outcome is SessionStatus.COMPLETED else "no_show"
    _event(db, session, action=action, actor_user_id=ctx.user.id, reason=notes)
    _audit_change(db, ctx, session, action, notes, meta)
    if outcome is SessionStatus.NO_SHOW:
        await _notify(db, ctx, session, "no_show", by_member=False)
    await db.commit()
    return session


# --- Slots ----------------------------------------------------------------------------------


async def available_slots(
    db: AsyncSession,
    *,
    ctx: GymContext,
    trainer: TrainerProfile,
    date_from: date,
    date_to: date,
    duration_minutes: int,
    step_minutes: int,
    member_id: uuid.UUID | None = None,
) -> list[tuple[datetime, datetime]]:
    tz = ZoneInfo(ctx.gym.timezone)
    duration, step = timedelta(minutes=duration_minutes), timedelta(minutes=step_minutes)
    by_weekday: dict[int, list[TrainerAvailability]] = defaultdict(list)
    for slot in await db.scalars(
        select(TrainerAvailability).where(TrainerAvailability.trainer_id == trainer.id)
    ):
        by_weekday[slot.weekday].append(slot)
    range_start = datetime.combine(date_from, datetime.min.time(), tz).astimezone(UTC)
    range_end = datetime.combine(date_to + timedelta(days=1), datetime.min.time(), tz).astimezone(
        UTC
    )
    busy_conditions: list[Any] = [TrainingSession.trainer_id == trainer.id]
    if member_id is not None:
        busy_conditions = [
            (TrainingSession.trainer_id == trainer.id) | (TrainingSession.member_id == member_id)
        ]
    busy = [
        (s, e)
        for s, e in await db.execute(
            select(TrainingSession.starts_at, TrainingSession.ends_at).where(
                *busy_conditions,
                TrainingSession.status != SessionStatus.CANCELLED.value,
                TrainingSession.starts_at < range_end,
                TrainingSession.ends_at > range_start,
            )
        )
    ]
    busy += [
        (s, e)
        for s, e in await db.execute(
            select(TrainerTimeOff.starts_at, TrainerTimeOff.ends_at).where(
                TrainerTimeOff.trainer_id == trainer.id,
                TrainerTimeOff.starts_at < range_end,
                TrainerTimeOff.ends_at > range_start,
            )
        )
    ]
    now = utcnow()
    result: list[tuple[datetime, datetime]] = []
    day = date_from
    while day <= date_to:
        for slot in sorted(by_weekday.get(day.isoweekday(), []), key=lambda s: s.start_time):
            wall = datetime.combine(day, slot.start_time)
            last = datetime.combine(day, slot.end_time)
            while wall + duration <= last:
                start = wall.replace(tzinfo=tz).astimezone(UTC)
                # Skip local times that do not exist (spring-forward gap).
                if start.astimezone(tz).replace(tzinfo=None) == wall:
                    end = start + duration
                    end_local = end.astimezone(tz).replace(tzinfo=None)
                    if (
                        start > now
                        and end_local <= last
                        and not any(s < end and e > start for s, e in busy)
                    ):
                        result.append((start, end))
                wall += step
        day += timedelta(days=1)
    return result
