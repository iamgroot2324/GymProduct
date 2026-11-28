"""Workout tracking (Milestone 5): members perform a day of their assigned plan version and
record what they actually did.

Integrity
* A workout is a day of the *assigned* (immutable) plan version; its exercise entries are
  created from that version's items in their original order, and the planned prescription is
  always read from those items, never copied or editable.
* One in-progress workout per member and one non-abandoned workout per assignment/day/date are
  enforced by unique indexes, so concurrent "start" requests cannot create duplicates.
* Every change locks the workout row first, serialising simultaneous set updates and the
  complete/abandon transitions. Re-recording a set number updates it (upsert on
  exercise_log_id + set_number), so retries never duplicate sets.
* Completed and abandoned workouts are immutable: the service refuses changes and database
  triggers (migration 0005) reject any UPDATE/INSERT touching them.

Access
* Members: only their own records (self endpoints). Staff with workouts:read: owners and
  managers see any member of the gym; trainers only members currently linked to them.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, UnprocessableError
from app.core.rbac import GymRole
from app.db.base import utcnow
from app.db.errors import violates_constraint
from app.models import (
    AssignmentStatus,
    ExerciseLogStatus,
    Member,
    WorkoutAssignment,
    WorkoutExerciseLog,
    WorkoutLog,
    WorkoutLogStatus,
    WorkoutPlanDay,
    WorkoutPlanItem,
    WorkoutPlanVersion,
    WorkoutSetLog,
)
from app.services.members import get_member, gym_today
from app.services.tenancy import GymContext
from app.services.trainers import own_trainer_profile, trainer_manages_member

ZERO = Decimal("0.00")


# --- Access ---------------------------------------------------------------------------------


async def member_for_staff(db: AsyncSession, ctx: GymContext, member_id: uuid.UUID) -> Member:
    """The member whose records a staff user wants to see (trainers: linked members only)."""
    member = await get_member(db, ctx=ctx, member_id=member_id)
    if ctx.role is GymRole.TRAINER:
        trainer = await own_trainer_profile(db, ctx)
        if trainer is None or not await trainer_manages_member(
            db, gym_id=ctx.gym.id, trainer_id=trainer.id, member_id=member.id
        ):
            raise PermissionDeniedError(
                "Trainers can only view workouts of members linked to them.",
                code="member_not_linked_to_trainer",
            )
    return member


async def get_log(
    db: AsyncSession,
    *,
    gym_id: uuid.UUID,
    member_id: uuid.UUID,
    workout_id: uuid.UUID,
    for_update: bool = False,
) -> WorkoutLog:
    stmt = select(WorkoutLog).where(
        WorkoutLog.id == workout_id, WorkoutLog.gym_id == gym_id, WorkoutLog.member_id == member_id
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    log = await db.scalar(stmt)
    if log is None:
        raise NotFoundError("Workout not found.", code="workout_not_found")
    return log


def _require_in_progress(log: WorkoutLog) -> None:
    if log.status != WorkoutLogStatus.IN_PROGRESS.value:
        raise ConflictError(
            f"This workout is {log.status}; finished workouts cannot be changed.",
            code="workout_finished",
        )


# --- Start ----------------------------------------------------------------------------------


def _in_progress_conflict(existing: uuid.UUID | None = None) -> ConflictError:
    return ConflictError(
        "You already have a workout in progress. Finish or abandon it first.",
        code="workout_in_progress",
        details=[{"field": "workout_id", "message": str(existing)}] if existing else None,
    )


async def start_workout(
    db: AsyncSession, *, ctx: GymContext, member: Member, assignment_id: uuid.UUID, day_number: int
) -> WorkoutLog:
    assignment = await db.scalar(
        select(WorkoutAssignment).where(
            WorkoutAssignment.id == assignment_id,
            WorkoutAssignment.gym_id == ctx.gym.id,
            WorkoutAssignment.member_id == member.id,
        )
    )
    if assignment is None:
        raise NotFoundError("Workout assignment not found.", code="assignment_not_found")
    if assignment.status != AssignmentStatus.ACTIVE.value:
        raise ConflictError(
            f"This plan is {assignment.status}; workouts can only be started from an active plan.",
            code="assignment_not_active",
        )
    today = gym_today(ctx.gym)
    if today < assignment.start_date:
        raise ConflictError("This plan has not started yet.", code="assignment_not_started")
    if today > assignment.end_date:
        raise ConflictError("This plan's period has ended.", code="assignment_expired")
    day = await db.scalar(
        select(WorkoutPlanDay).where(
            WorkoutPlanDay.version_id == assignment.plan_version_id,
            WorkoutPlanDay.day_number == day_number,
        )
    )
    if day is None:
        raise NotFoundError("This plan has no such day.", code="plan_day_not_found")
    if day.is_rest_day:
        raise UnprocessableError("This is a rest day; there is nothing to track.", code="rest_day")
    items = list(
        await db.scalars(
            select(WorkoutPlanItem)
            .where(WorkoutPlanItem.day_id == day.id)
            .order_by(WorkoutPlanItem.position)
        )
    )
    if not items:
        raise UnprocessableError("This day has no exercises.", code="day_has_no_exercises")
    existing = await db.scalar(
        select(WorkoutLog.id).where(
            WorkoutLog.member_id == member.id,
            WorkoutLog.status == WorkoutLogStatus.IN_PROGRESS.value,
        )
    )
    if existing is not None:
        raise _in_progress_conflict(existing)

    log = WorkoutLog(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        member_id=member.id,
        assignment_id=assignment.id,
        day_id=day.id,
        workout_date=today,
        status=WorkoutLogStatus.IN_PROGRESS.value,
        started_at=utcnow(),
    )
    db.add(log)
    try:
        await db.flush()  # exercise entries reference the workout
        for item in items:
            db.add(
                WorkoutExerciseLog(
                    id=uuid.uuid4(),
                    gym_id=ctx.gym.id,
                    workout_log_id=log.id,
                    plan_item_id=item.id,
                    exercise_id=item.exercise_id,
                )
            )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if violates_constraint(exc, "uq_workout_logs_one_in_progress"):
            raise _in_progress_conflict() from exc
        if violates_constraint(exc, "uq_workout_logs_day_per_date"):
            raise ConflictError(
                "This workout day has already been done today.", code="day_already_logged"
            ) from exc
        raise
    return log


async def current_workout(
    db: AsyncSession, *, gym_id: uuid.UUID, member_id: uuid.UUID
) -> WorkoutLog | None:
    return await db.scalar(
        select(WorkoutLog).where(
            WorkoutLog.gym_id == gym_id,
            WorkoutLog.member_id == member_id,
            WorkoutLog.status == WorkoutLogStatus.IN_PROGRESS.value,
        )
    )


# --- Recording ------------------------------------------------------------------------------


async def _exercise_entry(
    db: AsyncSession, log: WorkoutLog, exercise_log_id: uuid.UUID
) -> tuple[WorkoutExerciseLog, WorkoutPlanItem]:
    row = (
        await db.execute(
            select(WorkoutExerciseLog, WorkoutPlanItem)
            .join(WorkoutPlanItem, WorkoutPlanItem.id == WorkoutExerciseLog.plan_item_id)
            .where(
                WorkoutExerciseLog.id == exercise_log_id,
                WorkoutExerciseLog.workout_log_id == log.id,
            )
        )
    ).first()
    if row is None:
        raise NotFoundError(
            "Exercise not found in this workout.", code="workout_exercise_not_found"
        )
    return row[0], row[1]


async def record_set(
    db: AsyncSession,
    *,
    ctx: GymContext,
    member: Member,
    workout_id: uuid.UUID,
    exercise_log_id: uuid.UUID,
    set_number: int,
    values: dict[str, Any],
) -> WorkoutLog:
    log = await get_log(
        db, gym_id=ctx.gym.id, member_id=member.id, workout_id=workout_id, for_update=True
    )
    _require_in_progress(log)
    entry, item = await _exercise_entry(db, log, exercise_log_id)
    if entry.status == ExerciseLogStatus.SKIPPED.value:
        raise ConflictError("This exercise was skipped.", code="exercise_skipped")
    limit = min(50, item.sets + 10)
    if set_number > limit:
        raise UnprocessableError(
            f"Set number can be at most {limit} for this exercise.", code="set_number_out_of_range"
        )
    now = utcnow()
    stmt = pg_insert(WorkoutSetLog).values(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        exercise_log_id=entry.id,
        set_number=set_number,
        reps=values.get("reps"),
        weight_kg=values.get("weight_kg"),
        duration_seconds=values.get("duration_seconds"),
        recorded_at=now,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["exercise_log_id", "set_number"],
        set_={
            "reps": stmt.excluded.reps,
            "weight_kg": stmt.excluded.weight_kg,
            "duration_seconds": stmt.excluded.duration_seconds,
            "recorded_at": stmt.excluded.recorded_at,
        },
    )
    await db.execute(stmt)
    log.updated_at = now
    await db.commit()
    return log


async def set_exercise_status(
    db: AsyncSession,
    *,
    ctx: GymContext,
    member: Member,
    workout_id: uuid.UUID,
    exercise_log_id: uuid.UUID,
    status: ExerciseLogStatus,
    reason: str | None = None,
) -> WorkoutLog:
    log = await get_log(
        db, gym_id=ctx.gym.id, member_id=member.id, workout_id=workout_id, for_update=True
    )
    _require_in_progress(log)
    entry, _ = await _exercise_entry(db, log, exercise_log_id)
    if entry.status == status.value:
        raise ConflictError(
            f"This exercise is already {status.value}.", code="exercise_status_unchanged"
        )
    entry.status = status.value
    entry.completed_at = utcnow()
    entry.skip_reason = reason if status is ExerciseLogStatus.SKIPPED else None
    log.updated_at = utcnow()
    await db.commit()
    return log


async def finish_workout(
    db: AsyncSession,
    *,
    ctx: GymContext,
    member: Member,
    workout_id: uuid.UUID,
    status: WorkoutLogStatus,
    notes: str | None = None,
) -> WorkoutLog:
    log = await get_log(
        db, gym_id=ctx.gym.id, member_id=member.id, workout_id=workout_id, for_update=True
    )
    _require_in_progress(log)
    log.status = status.value
    if status is WorkoutLogStatus.COMPLETED:
        log.completed_at = utcnow()
        log.notes = notes
    await db.commit()
    return log


# --- Reading --------------------------------------------------------------------------------


@dataclass(slots=True)
class Totals:
    exercises_total: int = 0
    exercises_completed: int = 0
    exercises_skipped: int = 0
    sets_recorded: int = 0
    total_volume_kg: Decimal = ZERO


async def totals_for(db: AsyncSession, log_ids: list[uuid.UUID]) -> dict[uuid.UUID, Totals]:
    result: dict[uuid.UUID, Totals] = {i: Totals() for i in log_ids}
    if not log_ids:
        return result
    rows = await db.execute(
        select(
            WorkoutExerciseLog.workout_log_id,
            func.count(),
            func.count().filter(WorkoutExerciseLog.status == ExerciseLogStatus.COMPLETED.value),
            func.count().filter(WorkoutExerciseLog.status == ExerciseLogStatus.SKIPPED.value),
        )
        .where(WorkoutExerciseLog.workout_log_id.in_(log_ids))
        .group_by(WorkoutExerciseLog.workout_log_id)
    )
    for log_id, total, done, skipped in rows:
        result[log_id].exercises_total = int(total)
        result[log_id].exercises_completed = int(done)
        result[log_id].exercises_skipped = int(skipped)
    sets = await db.execute(
        select(
            WorkoutExerciseLog.workout_log_id,
            func.count(),
            func.coalesce(func.sum(WorkoutSetLog.reps * WorkoutSetLog.weight_kg), 0),
        )
        .join(WorkoutSetLog, WorkoutSetLog.exercise_log_id == WorkoutExerciseLog.id)
        .where(WorkoutExerciseLog.workout_log_id.in_(log_ids))
        .group_by(WorkoutExerciseLog.workout_log_id)
    )
    for log_id, count, volume in sets:
        result[log_id].sets_recorded = int(count)
        result[log_id].total_volume_kg = Decimal(str(volume or 0)).quantize(Decimal("0.01"))
    return result


HeaderRow = tuple[WorkoutLog, WorkoutPlanDay, WorkoutPlanVersion]


def _header_select() -> Any:
    return (
        select(WorkoutLog, WorkoutPlanDay, WorkoutPlanVersion)
        .join(WorkoutPlanDay, WorkoutPlanDay.id == WorkoutLog.day_id)
        .join(WorkoutPlanVersion, WorkoutPlanVersion.id == WorkoutPlanDay.version_id)
    )


async def list_workouts(
    db: AsyncSession,
    *,
    gym_id: uuid.UUID,
    member_id: uuid.UUID,
    status: str | None,
    limit: int,
    offset: int,
) -> tuple[list[HeaderRow], int]:
    conditions: list[Any] = [WorkoutLog.gym_id == gym_id, WorkoutLog.member_id == member_id]
    if status:
        conditions.append(WorkoutLog.status == status)
    total = await db.scalar(select(func.count()).select_from(WorkoutLog).where(*conditions))
    rows = await db.execute(
        _header_select()
        .where(*conditions)
        .order_by(WorkoutLog.workout_date.desc(), WorkoutLog.started_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return [(a, b, c) for a, b, c in rows], int(total or 0)


async def header(db: AsyncSession, log: WorkoutLog) -> HeaderRow:
    row = (await db.execute(_header_select().where(WorkoutLog.id == log.id))).one()
    return row[0], row[1], row[2]


async def exercise_rows(
    db: AsyncSession, log: WorkoutLog
) -> list[tuple[WorkoutExerciseLog, WorkoutPlanItem, list[WorkoutSetLog]]]:
    rows = list(
        await db.execute(
            select(WorkoutExerciseLog, WorkoutPlanItem)
            .join(WorkoutPlanItem, WorkoutPlanItem.id == WorkoutExerciseLog.plan_item_id)
            .where(WorkoutExerciseLog.workout_log_id == log.id)
            .order_by(WorkoutPlanItem.position)
        )
    )
    sets = (
        list(
            await db.scalars(
                select(WorkoutSetLog)
                .where(WorkoutSetLog.exercise_log_id.in_([r[0].id for r in rows]))
                .order_by(WorkoutSetLog.set_number)
            )
        )
        if rows
        else []
    )
    by_entry: dict[uuid.UUID, list[WorkoutSetLog]] = defaultdict(list)
    for s in sets:
        by_entry[s.exercise_log_id].append(s)
    return [(entry, item, by_entry[entry.id]) for entry, item in rows]


# --- Progress -------------------------------------------------------------------------------


async def progress(db: AsyncSession, *, ctx: GymContext, member_id: uuid.UUID) -> dict[str, Any]:
    today = gym_today(ctx.gym)
    completed = WorkoutLog.status == WorkoutLogStatus.COMPLETED.value
    base = [WorkoutLog.gym_id == ctx.gym.id, WorkoutLog.member_id == member_id]
    week_start = today - timedelta(days=today.weekday())
    counts = (
        await db.execute(
            select(
                func.count().filter(completed),
                func.count().filter(completed, WorkoutLog.workout_date > today - timedelta(days=7)),
                func.count().filter(
                    completed, WorkoutLog.workout_date > today - timedelta(days=30)
                ),
                func.count().filter(
                    WorkoutLog.status == WorkoutLogStatus.ABANDONED.value,
                    WorkoutLog.workout_date > today - timedelta(days=30),
                ),
                func.count().filter(completed, WorkoutLog.workout_date >= week_start),
            ).where(*base)
        )
    ).one()
    first_week = week_start - timedelta(weeks=7)
    week_expr = func.date_trunc("week", WorkoutLog.workout_date)
    weekly_rows = await db.execute(
        select(week_expr, func.count())
        .where(*base, completed, WorkoutLog.workout_date >= first_week)
        .group_by(week_expr)
    )
    per_week = {row[0].date(): int(row[1]) for row in weekly_rows}
    weekly = [
        {
            "week_start": first_week + timedelta(weeks=i),
            "completed": per_week.get(first_week + timedelta(weeks=i), 0),
        }
        for i in range(8)
    ]
    target = await db.scalar(
        select(WorkoutPlanVersion.days_per_week)
        .join(WorkoutAssignment, WorkoutAssignment.plan_version_id == WorkoutPlanVersion.id)
        .where(
            WorkoutAssignment.gym_id == ctx.gym.id,
            WorkoutAssignment.member_id == member_id,
            WorkoutAssignment.status == AssignmentStatus.ACTIVE.value,
        )
    )
    return {
        "completed_total": int(counts[0]),
        "completed_last_7_days": int(counts[1]),
        "completed_last_30_days": int(counts[2]),
        "abandoned_last_30_days": int(counts[3]),
        "current_week_completed": int(counts[4]),
        "weekly": weekly,
        "weekly_target": target,
        "personal_records": await personal_records(db, gym_id=ctx.gym.id, member_id=member_id),
    }


def _performed_sets(gym_id: uuid.UUID, member_id: uuid.UUID) -> Any:
    """Sets from completed workouts, excluding skipped exercises."""
    return (
        select(
            WorkoutExerciseLog.exercise_id,
            WorkoutPlanItem.exercise_name,
            WorkoutLog.id,
            WorkoutLog.workout_date,
            WorkoutSetLog.reps,
            WorkoutSetLog.weight_kg,
            WorkoutSetLog.duration_seconds,
        )
        .join(WorkoutExerciseLog, WorkoutExerciseLog.id == WorkoutSetLog.exercise_log_id)
        .join(WorkoutLog, WorkoutLog.id == WorkoutExerciseLog.workout_log_id)
        .join(WorkoutPlanItem, WorkoutPlanItem.id == WorkoutExerciseLog.plan_item_id)
        .where(
            WorkoutLog.gym_id == gym_id,
            WorkoutLog.member_id == member_id,
            WorkoutLog.status == WorkoutLogStatus.COMPLETED.value,
            func.coalesce(WorkoutExerciseLog.status, "") != ExerciseLogStatus.SKIPPED.value,
        )
    )


async def personal_records(
    db: AsyncSession, *, gym_id: uuid.UUID, member_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Records are kept per exercise id: different exercises (e.g. barbell vs dumbbell bench
    press) are never compared. Earliest date wins ties."""
    rows = await db.execute(
        _performed_sets(gym_id, member_id).order_by(WorkoutLog.workout_date, WorkoutLog.started_at)
    )
    records: dict[uuid.UUID, dict[str, Any]] = {}
    for exercise_id, name, _wid, day, reps, weight, duration in rows:
        rec = records.setdefault(
            exercise_id,
            {
                "exercise": {"id": exercise_id, "name": name},
                "heaviest_kg": None,
                "heaviest_reps": None,
                "heaviest_on": None,
                "most_reps": None,
                "most_reps_on": None,
                "longest_seconds": None,
                "longest_on": None,
            },
        )
        rec["exercise"]["name"] = name  # latest name used in a plan
        if (
            weight is not None
            and (reps or 0) >= 1
            and (rec["heaviest_kg"] is None or weight > rec["heaviest_kg"])
        ):
            rec.update(heaviest_kg=weight, heaviest_reps=reps, heaviest_on=day)
        if reps is not None and reps >= 1 and (rec["most_reps"] is None or reps > rec["most_reps"]):
            rec.update(most_reps=reps, most_reps_on=day)
        if duration and (rec["longest_seconds"] is None or duration > rec["longest_seconds"]):
            rec.update(longest_seconds=duration, longest_on=day)
    return sorted(records.values(), key=lambda r: str(r["exercise"]["name"]).lower())


async def exercise_history(
    db: AsyncSession, *, gym_id: uuid.UUID, member_id: uuid.UUID, exercise_id: uuid.UUID
) -> list[dict[str, Any]]:
    stmt = _performed_sets(gym_id, member_id).where(WorkoutExerciseLog.exercise_id == exercise_id)
    points: dict[uuid.UUID, dict[str, Any]] = {}
    for _eid, _name, workout_id, day, reps, weight, duration in await db.execute(
        stmt.order_by(WorkoutLog.workout_date, WorkoutLog.started_at)
    ):
        p = points.setdefault(
            workout_id,
            {
                "workout_id": workout_id,
                "workout_date": day,
                "sets": 0,
                "best_weight_kg": None,
                "best_reps": None,
                "volume_kg": ZERO,
                "longest_seconds": None,
            },
        )
        p["sets"] += 1
        if (
            weight is not None
            and (reps or 0) >= 1
            and (p["best_weight_kg"] is None or weight > p["best_weight_kg"])
        ):
            p["best_weight_kg"] = weight
        if reps is not None and (p["best_reps"] is None or reps > p["best_reps"]):
            p["best_reps"] = reps
        if reps and weight:
            p["volume_kg"] = (p["volume_kg"] + Decimal(reps) * weight).quantize(Decimal("0.01"))
        if duration and (p["longest_seconds"] is None or duration > p["longest_seconds"]):
            p["longest_seconds"] = duration
    return list(points.values())
