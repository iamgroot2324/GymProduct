"""Workout tracking (Milestone 5): members start a day of their assigned plan, record sets,
complete or skip exercises and finish the workout; members and authorised staff read history
and progress."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession, Pagination, PaginationDep, SelfWorkouts, WorkoutsReader
from app.models import ExerciseLogStatus, Member, WorkoutLog, WorkoutLogStatus
from app.schemas.common import Page, error_responses
from app.schemas.workout_tracking import (
    ExerciseHistoryPoint,
    ExerciseRefOut,
    ExerciseSkip,
    PlannedOut,
    ProgressOut,
    SetOut,
    SetRecord,
    WorkoutComplete,
    WorkoutExerciseOut,
    WorkoutOut,
    WorkoutStart,
    WorkoutSummaryOut,
    WorkoutTotals,
)
from app.services import workout_tracking as service
from app.services.attendance import self_member
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}", tags=["workout tracking"])
ERRORS = error_responses(401, 403, 404, 409, 422)
SetNumber = Annotated[int, Path(ge=1, le=50)]


def _summary(row: service.HeaderRow, totals: service.Totals) -> WorkoutSummaryOut:
    log, day, version = row
    return WorkoutSummaryOut(
        id=log.id,
        status=WorkoutLogStatus(log.status),
        workout_date=log.workout_date,
        assignment_id=log.assignment_id,
        plan_name=version.name,
        plan_version=version.version,
        day_number=day.day_number,
        day_title=day.title,
        started_at=log.started_at,
        completed_at=log.completed_at,
        totals=WorkoutTotals(
            exercises_total=totals.exercises_total,
            exercises_completed=totals.exercises_completed,
            exercises_skipped=totals.exercises_skipped,
            sets_recorded=totals.sets_recorded,
            total_volume_kg=totals.total_volume_kg,
        ),
    )


async def workout_out(db: AsyncSession, log: WorkoutLog) -> WorkoutOut:
    row = await service.header(db, log)
    totals = (await service.totals_for(db, [log.id]))[log.id]
    exercises = await service.exercise_rows(db, log)
    return WorkoutOut(
        **_summary(row, totals).model_dump(),
        day_notes=row[1].notes,
        notes=log.notes,
        exercises=[
            WorkoutExerciseOut(
                id=entry.id,
                position=item.position,
                exercise=ExerciseRefOut(id=item.exercise_id, name=item.exercise_name),
                planned=PlannedOut(
                    sets=item.sets,
                    reps_min=item.reps_min,
                    reps_max=item.reps_max,
                    load_kg=item.load_kg,
                    rest_seconds=item.rest_seconds,
                    duration_seconds=item.duration_seconds,
                    notes=item.notes,
                ),
                status=ExerciseLogStatus(entry.status) if entry.status else None,
                skip_reason=entry.skip_reason,
                completed_at=entry.completed_at,
                sets=[SetOut.model_validate(s, from_attributes=True) for s in sets],
            )
            for entry, item, sets in exercises
        ],
    )


async def _history_page(
    db: AsyncSession,
    gym_id: uuid.UUID,
    member: Member,
    status_filter: WorkoutLogStatus | None,
    page: Pagination,
) -> Page[WorkoutSummaryOut]:
    rows, total = await service.list_workouts(
        db,
        gym_id=gym_id,
        member_id=member.id,
        status=status_filter.value if status_filter else None,
        limit=page.limit,
        offset=page.offset,
    )
    totals = await service.totals_for(db, [r[0].id for r in rows])
    return Page[WorkoutSummaryOut](
        items=[_summary(r, totals[r[0].id]) for r in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


StatusQ = Annotated[WorkoutLogStatus | None, Query(alias="status")]


# --- Member self-service ------------------------------------------------------------------------


@router.post(
    "/me/workouts",
    status_code=status.HTTP_201_CREATED,
    response_model=WorkoutOut,
    responses=ERRORS,
    summary="Start a workout (a day of my active plan)",
)
async def start(payload: WorkoutStart, ctx: SelfWorkouts, db: DbSession) -> WorkoutOut:
    member = await self_member(db, ctx)
    log = await service.start_workout(
        db,
        ctx=ctx,
        member=member,
        assignment_id=payload.assignment_id,
        day_number=payload.day_number,
    )
    return await workout_out(db, log)


@router.get(
    "/me/workouts/current",
    response_model=WorkoutOut,
    responses={204: {"description": "No workout in progress."}, **error_responses(401, 403, 404)},
    summary="My workout in progress (204 if none)",
)
async def current(ctx: SelfWorkouts, db: DbSession) -> WorkoutOut | Response:
    member = await self_member(db, ctx)
    log = await service.current_workout(db, gym_id=ctx.gym.id, member_id=member.id)
    if log is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return await workout_out(db, log)


@router.get(
    "/me/workouts",
    response_model=Page[WorkoutSummaryOut],
    responses=error_responses(401, 403, 404, 422),
    summary="My workout history",
)
async def my_history(
    ctx: SelfWorkouts, db: DbSession, page: PaginationDep, status_filter: StatusQ = None
) -> Page[WorkoutSummaryOut]:
    return await _history_page(db, ctx.gym.id, await self_member(db, ctx), status_filter, page)


@router.get(
    "/me/workouts/{workout_id}",
    response_model=WorkoutOut,
    responses=error_responses(401, 403, 404),
    summary="One of my workouts (planned vs actual)",
)
async def my_workout(workout_id: uuid.UUID, ctx: SelfWorkouts, db: DbSession) -> WorkoutOut:
    member = await self_member(db, ctx)
    return await workout_out(
        db, await service.get_log(db, gym_id=ctx.gym.id, member_id=member.id, workout_id=workout_id)
    )


@router.put(
    "/me/workouts/{workout_id}/exercises/{exercise_log_id}/sets/{set_number}",
    response_model=WorkoutOut,
    responses=ERRORS,
    summary="Record (or correct) a set: reps, weight and/or duration",
)
async def record_set(
    workout_id: uuid.UUID,
    exercise_log_id: uuid.UUID,
    set_number: SetNumber,
    payload: SetRecord,
    ctx: SelfWorkouts,
    db: DbSession,
) -> WorkoutOut:
    member = await self_member(db, ctx)
    log = await service.record_set(
        db,
        ctx=ctx,
        member=member,
        workout_id=workout_id,
        exercise_log_id=exercise_log_id,
        set_number=set_number,
        values=payload.model_dump(),
    )
    return await workout_out(db, log)


@router.post(
    "/me/workouts/{workout_id}/exercises/{exercise_log_id}/complete",
    response_model=WorkoutOut,
    responses=ERRORS,
    summary="Mark an exercise as completed",
)
async def complete_exercise(
    workout_id: uuid.UUID, exercise_log_id: uuid.UUID, ctx: SelfWorkouts, db: DbSession
) -> WorkoutOut:
    member = await self_member(db, ctx)
    log = await service.set_exercise_status(
        db,
        ctx=ctx,
        member=member,
        workout_id=workout_id,
        exercise_log_id=exercise_log_id,
        status=ExerciseLogStatus.COMPLETED,
    )
    return await workout_out(db, log)


@router.post(
    "/me/workouts/{workout_id}/exercises/{exercise_log_id}/skip",
    response_model=WorkoutOut,
    responses=ERRORS,
    summary="Skip an exercise (optional reason)",
)
async def skip_exercise(
    workout_id: uuid.UUID,
    exercise_log_id: uuid.UUID,
    payload: ExerciseSkip,
    ctx: SelfWorkouts,
    db: DbSession,
) -> WorkoutOut:
    member = await self_member(db, ctx)
    log = await service.set_exercise_status(
        db,
        ctx=ctx,
        member=member,
        workout_id=workout_id,
        exercise_log_id=exercise_log_id,
        status=ExerciseLogStatus.SKIPPED,
        reason=payload.reason,
    )
    return await workout_out(db, log)


@router.post(
    "/me/workouts/{workout_id}/complete",
    response_model=WorkoutOut,
    responses=ERRORS,
    summary="Complete the workout (it becomes read-only history)",
)
async def complete(
    workout_id: uuid.UUID, payload: WorkoutComplete, ctx: SelfWorkouts, db: DbSession
) -> WorkoutOut:
    member = await self_member(db, ctx)
    log = await service.finish_workout(
        db,
        ctx=ctx,
        member=member,
        workout_id=workout_id,
        status=WorkoutLogStatus.COMPLETED,
        notes=payload.notes,
    )
    return await workout_out(db, log)


@router.post(
    "/me/workouts/{workout_id}/abandon",
    response_model=WorkoutOut,
    responses=ERRORS,
    summary="Abandon the workout (kept in history; the day can be started again)",
)
async def abandon(workout_id: uuid.UUID, ctx: SelfWorkouts, db: DbSession) -> WorkoutOut:
    member = await self_member(db, ctx)
    log = await service.finish_workout(
        db, ctx=ctx, member=member, workout_id=workout_id, status=WorkoutLogStatus.ABANDONED
    )
    return await workout_out(db, log)


@router.get(
    "/me/progress",
    response_model=ProgressOut,
    responses=error_responses(401, 403, 404),
    summary="My progress: completed workouts, weekly consistency, personal records",
)
async def my_progress(ctx: SelfWorkouts, db: DbSession) -> ProgressOut:
    member = await self_member(db, ctx)
    return ProgressOut.model_validate(await service.progress(db, ctx=ctx, member_id=member.id))


@router.get(
    "/me/progress/exercises/{exercise_id}",
    response_model=list[ExerciseHistoryPoint],
    responses=error_responses(401, 403, 404),
    summary="My performance history for one exercise",
)
async def my_exercise_history(
    exercise_id: uuid.UUID, ctx: SelfWorkouts, db: DbSession
) -> list[ExerciseHistoryPoint]:
    member = await self_member(db, ctx)
    points = await service.exercise_history(
        db, gym_id=ctx.gym.id, member_id=member.id, exercise_id=exercise_id
    )
    return [ExerciseHistoryPoint.model_validate(p) for p in points]


# --- Staff (owners/managers: any member; trainers: linked members) ------------------------------


async def _staff_member(db: AsyncSession, ctx: GymContext, member_id: uuid.UUID) -> Member:
    return await service.member_for_staff(db, ctx, member_id)


@router.get(
    "/members/{member_id}/workouts",
    response_model=Page[WorkoutSummaryOut],
    responses=error_responses(401, 403, 404, 422),
    summary="A member's workout history",
)
async def member_history(
    member_id: uuid.UUID,
    ctx: WorkoutsReader,
    db: DbSession,
    page: PaginationDep,
    status_filter: StatusQ = None,
) -> Page[WorkoutSummaryOut]:
    member = await _staff_member(db, ctx, member_id)
    return await _history_page(db, ctx.gym.id, member, status_filter, page)


@router.get(
    "/members/{member_id}/workouts/{workout_id}",
    response_model=WorkoutOut,
    responses=error_responses(401, 403, 404),
    summary="One of a member's workouts",
)
async def member_workout(
    member_id: uuid.UUID, workout_id: uuid.UUID, ctx: WorkoutsReader, db: DbSession
) -> WorkoutOut:
    member = await _staff_member(db, ctx, member_id)
    return await workout_out(
        db, await service.get_log(db, gym_id=ctx.gym.id, member_id=member.id, workout_id=workout_id)
    )


@router.get(
    "/members/{member_id}/progress",
    response_model=ProgressOut,
    responses=error_responses(401, 403, 404),
    summary="A member's progress summary",
)
async def member_progress(member_id: uuid.UUID, ctx: WorkoutsReader, db: DbSession) -> ProgressOut:
    member = await _staff_member(db, ctx, member_id)
    return ProgressOut.model_validate(await service.progress(db, ctx=ctx, member_id=member.id))


@router.get(
    "/members/{member_id}/progress/exercises/{exercise_id}",
    response_model=list[ExerciseHistoryPoint],
    responses=error_responses(401, 403, 404),
    summary="A member's performance history for one exercise",
)
async def member_exercise_history(
    member_id: uuid.UUID, exercise_id: uuid.UUID, ctx: WorkoutsReader, db: DbSession
) -> list[ExerciseHistoryPoint]:
    member = await _staff_member(db, ctx, member_id)
    points = await service.exercise_history(
        db, gym_id=ctx.gym.id, member_id=member.id, exercise_id=exercise_id
    )
    return [ExerciseHistoryPoint.model_validate(p) for p in points]
