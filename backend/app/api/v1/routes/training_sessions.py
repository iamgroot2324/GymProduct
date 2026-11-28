"""Personal-training sessions (Milestone 5): staff scheduling (owners/managers/receptionists
for the gym, trainers for their own sessions), member self-booking, available slots."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    DbSession,
    GymReader,
    PaginationDep,
    RequestMetaDep,
    SelfWorkouts,
    SessionsManager,
    SessionsReader,
)
from app.core.errors import PermissionDeniedError, UnprocessableError
from app.core.rbac import Permission
from app.models import EmploymentStatus, SessionStatus, TrainerProfile, TrainingSession
from app.schemas.common import Page, error_responses
from app.schemas.training_session import (
    AvailableSlotsOut,
    BookableTrainerOut,
    BookingState,
    CancelRequest,
    MySessionBook,
    MySessionOut,
    MySessionReschedule,
    OutcomeRequest,
    SessionBook,
    SessionDetailOut,
    SessionEventOut,
    SessionMember,
    SessionOut,
    SessionPerson,
    SessionReschedule,
    SlotOut,
    SlotQuery,
)
from app.services import training_sessions as service
from app.services.attendance import self_member
from app.services.members import get_member, gym_today
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}", tags=["training sessions"])
ERRORS = error_responses(401, 403, 404, 409, 422)
When = Literal["upcoming", "past", "all"]


def booking_state(session: TrainingSession) -> BookingState:
    if session.status == SessionStatus.SCHEDULED.value:
        return "confirmed" if session.confirmed_at else "pending_confirmation"
    return session.status  # type: ignore[return-value]


def _minutes(session: TrainingSession) -> int:
    return int((session.ends_at - session.starts_at).total_seconds() // 60)


def session_out(row: service.Row, actor: service.Actor) -> SessionOut:
    session, trainer, member = row
    return SessionOut(
        id=session.id,
        trainer=SessionPerson(id=trainer.id, full_name=trainer.full_name),
        member=SessionMember(
            id=member.id, full_name=member.full_name, member_code=member.member_code
        ),
        starts_at=session.starts_at,
        ends_at=session.ends_at,
        duration_minutes=_minutes(session),
        status=SessionStatus(session.status),
        booking_state=booking_state(session),
        confirmed_at=session.confirmed_at,
        outside_availability=session.outside_availability,
        override_reason=session.override_reason,
        cancel_reason=session.cancel_reason,
        cancelled_at=session.cancelled_at,
        completed_at=session.completed_at,
        notes=session.notes,
        can_manage=actor.can_manage(session),
        created_at=session.created_at,
    )


async def detail_out(db: AsyncSession, ctx: GymContext, session_id: uuid.UUID) -> SessionDetailOut:
    actor = await service.actor_for(db, ctx)
    row = await service.get_row(db, actor=actor, session_id=session_id)
    return SessionDetailOut(
        **session_out(row, actor).model_dump(),
        timezone=ctx.gym.timezone,
        history=[
            SessionEventOut(
                id=e.id,
                action=e.action,
                reason=e.reason,
                actor_name=u.full_name if u else None,
                occurred_at=e.occurred_at,
                details=dict(e.details or {}),
            )
            for e, u in await service.history(db, session_id)
        ],
    )


def my_out(row: service.Row) -> MySessionOut:
    session, trainer, _ = row
    return MySessionOut(
        id=session.id,
        trainer_id=trainer.id,
        trainer_name=trainer.full_name,
        starts_at=session.starts_at,
        ends_at=session.ends_at,
        duration_minutes=_minutes(session),
        status=SessionStatus(session.status),
        booking_state=booking_state(session),
        cancel_reason=session.cancel_reason,
        notes=session.notes,
        can_change=service.member_can_change(session),
    )


# --- Staff --------------------------------------------------------------------------------------


@router.get(
    "/training-sessions",
    response_model=Page[SessionOut],
    responses=error_responses(401, 403, 404, 422),
    summary="Training sessions (trainers see only their own)",
)
async def list_sessions(
    ctx: SessionsReader,
    db: DbSession,
    page: PaginationDep,
    trainer_id: uuid.UUID | None = None,
    member_id: uuid.UUID | None = None,
    status_filter: Annotated[SessionStatus | None, Query(alias="status")] = None,
    when: When = "upcoming",
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> Page[SessionOut]:
    actor = await service.actor_for(db, ctx)
    rows, total = await service.list_sessions(
        db,
        actor=actor,
        query=service.SessionQuery(
            trainer_id=trainer_id,
            member_id=member_id,
            status=status_filter.value if status_filter else None,
            when=when,
            date_from=date_from,
            date_to=date_to,
            limit=page.limit,
            offset=page.offset,
        ),
    )
    return Page[SessionOut](
        items=[session_out(r, actor) for r in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "/training-sessions",
    status_code=status.HTTP_201_CREATED,
    response_model=SessionDetailOut,
    responses=ERRORS,
    summary="Book a session (owners/managers may override availability with a reason)",
)
async def book(
    payload: SessionBook, ctx: SessionsManager, db: DbSession, meta: RequestMetaDep
) -> SessionDetailOut:
    member = await get_member(db, ctx=ctx, member_id=payload.member_id)
    session = await service.book(
        db,
        ctx=ctx,
        trainer_id=payload.trainer_id,
        member=member,
        starts_at=payload.starts_at,
        duration_minutes=payload.duration_minutes,
        notes=payload.notes,
        override_reason=payload.override_reason,
        by_member=False,
        meta=meta,
    )
    return await detail_out(db, ctx, session.id)


@router.get(
    "/training-sessions/{session_id}",
    response_model=SessionDetailOut,
    responses=error_responses(401, 403, 404),
    summary="Session details and history",
)
async def get_session(
    session_id: uuid.UUID, ctx: SessionsReader, db: DbSession
) -> SessionDetailOut:
    return await detail_out(db, ctx, session_id)


@router.post(
    "/training-sessions/{session_id}/confirm",
    response_model=SessionDetailOut,
    responses=ERRORS,
    summary="Confirm a member's booking or reschedule",
)
async def confirm(
    session_id: uuid.UUID, ctx: SessionsManager, db: DbSession, meta: RequestMetaDep
) -> SessionDetailOut:
    await service.confirm(db, ctx=ctx, session_id=session_id, meta=meta)
    return await detail_out(db, ctx, session_id)


@router.post(
    "/training-sessions/{session_id}/cancel",
    response_model=SessionDetailOut,
    responses=ERRORS,
    summary="Cancel a session (reason required)",
)
async def cancel(
    session_id: uuid.UUID,
    payload: CancelRequest,
    ctx: SessionsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> SessionDetailOut:
    await service.cancel(
        db, ctx=ctx, session_id=session_id, reason=payload.reason, member_id=None, meta=meta
    )
    return await detail_out(db, ctx, session_id)


@router.post(
    "/training-sessions/{session_id}/reschedule",
    response_model=SessionDetailOut,
    responses=ERRORS,
    summary="Move a session (availability re-checked; override for managers)",
)
async def reschedule(
    session_id: uuid.UUID,
    payload: SessionReschedule,
    ctx: SessionsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> SessionDetailOut:
    await service.reschedule(
        db,
        ctx=ctx,
        session_id=session_id,
        starts_at=payload.starts_at,
        duration_minutes=payload.duration_minutes,
        reason=payload.reason,
        override_reason=payload.override_reason,
        member_id=None,
        meta=meta,
    )
    return await detail_out(db, ctx, session_id)


@router.post(
    "/training-sessions/{session_id}/complete",
    response_model=SessionDetailOut,
    responses=ERRORS,
    summary="Record that the session took place",
)
async def complete(
    session_id: uuid.UUID,
    payload: OutcomeRequest,
    ctx: SessionsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> SessionDetailOut:
    await service.record_outcome(
        db,
        ctx=ctx,
        session_id=session_id,
        outcome=SessionStatus.COMPLETED,
        notes=payload.notes,
        meta=meta,
    )
    return await detail_out(db, ctx, session_id)


@router.post(
    "/training-sessions/{session_id}/no-show",
    response_model=SessionDetailOut,
    responses=ERRORS,
    summary="Record that the member did not attend",
)
async def no_show(
    session_id: uuid.UUID,
    payload: OutcomeRequest,
    ctx: SessionsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> SessionDetailOut:
    await service.record_outcome(
        db,
        ctx=ctx,
        session_id=session_id,
        outcome=SessionStatus.NO_SHOW,
        notes=payload.notes,
        meta=meta,
    )
    return await detail_out(db, ctx, session_id)


@router.get(
    "/training-sessions-slots",
    response_model=AvailableSlotsOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Free slots for a trainer (staff with sessions:read, or members)",
)
async def available_slots(
    ctx: GymReader,
    db: DbSession,
    trainer_id: uuid.UUID,
    date_from: Annotated[date | None, Query(description="Gym-local date; default today.")] = None,
    date_to: Annotated[date | None, Query(description="Default: 13 days after date_from.")] = None,
    duration_minutes: Annotated[int, Query(ge=15, le=240, multiple_of=5)] = 60,
    step_minutes: Annotated[int, Query(ge=15, le=60, multiple_of=15)] = 30,
) -> AvailableSlotsOut:
    if (
        Permission.SESSIONS_READ not in ctx.permissions
        and Permission.SELF_WORKOUTS not in ctx.permissions
    ):
        raise PermissionDeniedError(
            "Your role cannot view trainer availability.", code="insufficient_permissions"
        )
    start = date_from or gym_today(ctx.gym)
    try:
        query = SlotQuery(date_from=start, date_to=date_to or start + timedelta(days=13))
    except ValidationError as exc:
        raise UnprocessableError(
            "Choose a range of at most 31 days.", code="invalid_range"
        ) from exc
    trainer = await service.bookable_trainer(db, ctx, trainer_id)
    member_id = ctx.membership.member_id if Permission.SELF_WORKOUTS in ctx.permissions else None
    slots = await service.available_slots(
        db,
        ctx=ctx,
        trainer=trainer,
        date_from=query.date_from,
        date_to=query.date_to,
        duration_minutes=duration_minutes,
        step_minutes=step_minutes,
        member_id=member_id,
    )
    return AvailableSlotsOut(
        trainer_id=trainer.id,
        timezone=ctx.gym.timezone,
        duration_minutes=duration_minutes,
        slots=[SlotOut(starts_at=s, ends_at=e) for s, e in slots],
    )


# --- Members ------------------------------------------------------------------------------------


@router.get(
    "/me/bookable-trainers",
    response_model=list[BookableTrainerOut],
    responses=error_responses(401, 403, 404),
    summary="Active trainers I can book",
)
async def bookable_trainers(ctx: SelfWorkouts, db: DbSession) -> list[BookableTrainerOut]:
    rows = await db.scalars(
        select(TrainerProfile)
        .where(
            TrainerProfile.gym_id == ctx.gym.id,
            TrainerProfile.employment_status == EmploymentStatus.ACTIVE.value,
        )
        .order_by(TrainerProfile.full_name)
    )
    return [
        BookableTrainerOut(
            id=t.id,
            full_name=t.full_name,
            specializations=list(t.specializations or []),
            has_photo=t.has_photo,
        )
        for t in rows
    ]


@router.get(
    "/me/training-sessions",
    response_model=Page[MySessionOut],
    responses=error_responses(401, 403, 404, 422),
    summary="My training sessions",
)
async def my_sessions(
    ctx: SelfWorkouts, db: DbSession, page: PaginationDep, when: When = "upcoming"
) -> Page[MySessionOut]:
    member = await self_member(db, ctx)
    actor = await service.actor_for(db, ctx)
    rows, total = await service.list_sessions(
        db,
        actor=actor,
        own_member_id=member.id,
        query=service.SessionQuery(when=when, limit=page.limit, offset=page.offset),
    )
    return Page[MySessionOut](
        items=[my_out(r) for r in rows], total=total, limit=page.limit, offset=page.offset
    )


@router.post(
    "/me/training-sessions",
    status_code=status.HTTP_201_CREATED,
    response_model=MySessionOut,
    responses=ERRORS,
    summary="Book a session with a trainer (pending their confirmation)",
)
async def my_book(
    payload: MySessionBook, ctx: SelfWorkouts, db: DbSession, meta: RequestMetaDep
) -> MySessionOut:
    member = await self_member(db, ctx)
    session = await service.book(
        db,
        ctx=ctx,
        trainer_id=payload.trainer_id,
        member=member,
        starts_at=payload.starts_at,
        duration_minutes=payload.duration_minutes,
        notes=payload.notes,
        override_reason=None,
        by_member=True,
        meta=meta,
    )
    actor = await service.actor_for(db, ctx)
    return my_out(
        await service.get_row(db, actor=actor, session_id=session.id, member_id=member.id)
    )


@router.get(
    "/me/training-sessions/{session_id}",
    response_model=MySessionOut,
    responses=error_responses(401, 403, 404),
    summary="One of my sessions",
)
async def my_session(session_id: uuid.UUID, ctx: SelfWorkouts, db: DbSession) -> MySessionOut:
    member = await self_member(db, ctx)
    actor = await service.actor_for(db, ctx)
    return my_out(
        await service.get_row(db, actor=actor, session_id=session_id, member_id=member.id)
    )


@router.post(
    "/me/training-sessions/{session_id}/cancel",
    response_model=MySessionOut,
    responses=ERRORS,
    summary="Cancel my session (until 2 hours before it starts)",
)
async def my_cancel(
    session_id: uuid.UUID,
    payload: CancelRequest,
    ctx: SelfWorkouts,
    db: DbSession,
    meta: RequestMetaDep,
) -> MySessionOut:
    member = await self_member(db, ctx)
    await service.cancel(
        db, ctx=ctx, session_id=session_id, reason=payload.reason, member_id=member.id, meta=meta
    )
    return await my_session(session_id, ctx, db)


@router.post(
    "/me/training-sessions/{session_id}/reschedule",
    response_model=MySessionOut,
    responses=ERRORS,
    summary="Move my session (needs the trainer's confirmation again)",
)
async def my_reschedule(
    session_id: uuid.UUID,
    payload: MySessionReschedule,
    ctx: SelfWorkouts,
    db: DbSession,
    meta: RequestMetaDep,
) -> MySessionOut:
    member = await self_member(db, ctx)
    await service.reschedule(
        db,
        ctx=ctx,
        session_id=session_id,
        starts_at=payload.starts_at,
        duration_minutes=payload.duration_minutes,
        reason=payload.reason,
        override_reason=None,
        member_id=member.id,
        meta=meta,
    )
    return await my_session(session_id, ctx, db)
