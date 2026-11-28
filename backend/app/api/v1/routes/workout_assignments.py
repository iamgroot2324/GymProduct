"""Member workout assignments (Milestone 5): staff assign published plan versions, pause,
resume and end them; members read their own assignments (member-app logins)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    DbSession,
    PaginationDep,
    RequestMetaDep,
    SelfWorkouts,
    WorkoutsManager,
    WorkoutsReader,
)
from app.api.v1.routes.workout_plans import version_out
from app.core.context import RequestMeta
from app.models import AssignmentKind, AssignmentStatus, User, WorkoutPlanVersion
from app.schemas.common import Page, error_responses
from app.schemas.workout_assignment import (
    AssignmentCreate,
    AssignmentDetailOut,
    AssignmentEventOut,
    AssignmentMemberRef,
    AssignmentOut,
    AssignmentPlanRef,
    AssignmentStatusFilter,
    AssignmentTrainerRef,
    MyAssignmentDetailOut,
    MyAssignmentOut,
    OptionalReason,
    StatusReason,
)
from app.services import workout_assignments as service
from app.services.attendance import self_member
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}", tags=["workout assignments"])
ERRORS = error_responses(401, 403, 404, 409, 422)


def assignment_out(row: service.Row, actor: service.Actor) -> AssignmentOut:
    assignment, member, plan, version, trainer = row
    return AssignmentOut(
        id=assignment.id,
        member=AssignmentMemberRef(
            id=member.id, member_code=member.member_code, full_name=member.full_name
        ),
        plan=AssignmentPlanRef(
            id=plan.id,
            name=plan.name,
            version=version.version,
            version_name=version.name,
            latest_version=plan.current_version,
            newer_version_available=plan.current_version > version.version,
        ),
        trainer=AssignmentTrainerRef(id=trainer.id, full_name=trainer.full_name)
        if trainer
        else None,
        kind=AssignmentKind(assignment.kind),
        status=AssignmentStatus(assignment.status),
        status_reason=assignment.status_reason,
        start_date=assignment.start_date,
        end_date=assignment.end_date,
        instructions=assignment.instructions,
        can_manage=actor.can_manage(assignment),
        created_at=assignment.created_at,
        updated_at=assignment.updated_at,
    )


async def _version_author(db: AsyncSession, version: WorkoutPlanVersion) -> User | None:
    return await db.get(User, version.created_by_user_id) if version.created_by_user_id else None


async def detail_out(
    db: AsyncSession, ctx: GymContext, actor: service.Actor, assignment_id: uuid.UUID
) -> AssignmentDetailOut:
    row = await service.get_row(db, actor=actor, assignment_id=assignment_id)
    version = row[3]
    events = await service.history(db, assignment_id=assignment_id)
    return AssignmentDetailOut(
        **assignment_out(row, actor).model_dump(),
        history=[
            AssignmentEventOut(
                id=e.id,
                action=e.action,
                reason=e.reason,
                actor_name=u.full_name if u else None,
                occurred_at=e.occurred_at,
                details=dict(e.details or {}),
            )
            for e, u in events
        ],
        plan_version=await version_out(db, ctx, version, await _version_author(db, version)),
    )


# --- Staff --------------------------------------------------------------------------------------


@router.get(
    "/workout-assignments",
    response_model=Page[AssignmentOut],
    responses=error_responses(401, 403, 404, 422),
    summary="List assignments (filter by member, trainer, plan, status)",
)
async def list_assignments(
    ctx: WorkoutsReader,
    db: DbSession,
    page: PaginationDep,
    member_id: uuid.UUID | None = None,
    trainer_id: uuid.UUID | None = None,
    plan_id: uuid.UUID | None = None,
    status_filter: Annotated[AssignmentStatusFilter | None, Query(alias="status")] = None,
) -> Page[AssignmentOut]:
    actor = await service.actor_for(db, ctx)
    rows, total = await service.list_assignments(
        db,
        actor=actor,
        query=service.AssignmentQuery(
            member_id=member_id,
            trainer_id=trainer_id,
            plan_id=plan_id,
            status=status_filter,
            limit=page.limit,
            offset=page.offset,
        ),
    )
    return Page[AssignmentOut](
        items=[assignment_out(r, actor) for r in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "/workout-assignments",
    status_code=status.HTTP_201_CREATED,
    response_model=AssignmentDetailOut,
    responses=ERRORS,
    summary="Assign a published plan version to a member",
)
async def create_assignment(
    payload: AssignmentCreate, ctx: WorkoutsManager, db: DbSession, meta: RequestMetaDep
) -> AssignmentDetailOut:
    assignment = await service.create_assignment(
        db, ctx=ctx, data=payload.model_dump(mode="python"), meta=meta
    )
    return await detail_out(db, ctx, await service.actor_for(db, ctx), assignment.id)


@router.get(
    "/workout-assignments/{assignment_id}",
    response_model=AssignmentDetailOut,
    responses=error_responses(401, 403, 404),
    summary="Assignment details, history and the exact assigned plan version",
)
async def get_assignment(
    assignment_id: uuid.UUID, ctx: WorkoutsReader, db: DbSession
) -> AssignmentDetailOut:
    return await detail_out(db, ctx, await service.actor_for(db, ctx), assignment_id)


async def _change(
    db: AsyncSession,
    ctx: GymContext,
    assignment_id: uuid.UUID,
    action: str,
    reason: str | None,
    meta: RequestMeta,
) -> AssignmentDetailOut:
    await service.change_status(
        db, ctx=ctx, assignment_id=assignment_id, action=action, reason=reason, meta=meta
    )
    return await detail_out(db, ctx, await service.actor_for(db, ctx), assignment_id)


@router.post(
    "/workout-assignments/{assignment_id}/pause",
    response_model=AssignmentDetailOut,
    responses=ERRORS,
    summary="Pause an active assignment (reason required)",
)
async def pause(
    assignment_id: uuid.UUID,
    payload: StatusReason,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> AssignmentDetailOut:
    return await _change(db, ctx, assignment_id, "pause", payload.reason, meta)


@router.post(
    "/workout-assignments/{assignment_id}/resume",
    response_model=AssignmentDetailOut,
    responses=ERRORS,
    summary="Resume a paused assignment",
)
async def resume(
    assignment_id: uuid.UUID,
    payload: OptionalReason,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> AssignmentDetailOut:
    return await _change(db, ctx, assignment_id, "resume", payload.reason, meta)


@router.post(
    "/workout-assignments/{assignment_id}/end",
    response_model=AssignmentDetailOut,
    responses=ERRORS,
    summary="End an assignment (reason required; kept in history)",
)
async def end(
    assignment_id: uuid.UUID,
    payload: StatusReason,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> AssignmentDetailOut:
    return await _change(db, ctx, assignment_id, "end", payload.reason, meta)


# --- Member self-service ------------------------------------------------------------------------


def my_out(row: service.Row) -> MyAssignmentOut:
    assignment, _, _, version, trainer = row
    return MyAssignmentOut(
        id=assignment.id,
        plan_name=version.name,
        version=version.version,
        trainer_name=trainer.full_name if trainer else None,
        kind=AssignmentKind(assignment.kind),
        status=AssignmentStatus(assignment.status),
        start_date=assignment.start_date,
        end_date=assignment.end_date,
        instructions=assignment.instructions,
        assigned_at=assignment.created_at,
    )


@router.get(
    "/me/workout-assignments",
    response_model=Page[MyAssignmentOut],
    responses=error_responses(401, 403, 404),
    summary="My workout assignments (current and previous)",
)
async def my_assignments(
    ctx: SelfWorkouts, db: DbSession, page: PaginationDep
) -> Page[MyAssignmentOut]:
    member = await self_member(db, ctx)
    actor = await service.actor_for(db, ctx)
    rows, total = await service.list_assignments(
        db,
        actor=actor,
        query=service.AssignmentQuery(member_id=member.id, limit=page.limit, offset=page.offset),
    )
    return Page[MyAssignmentOut](
        items=[my_out(r) for r in rows], total=total, limit=page.limit, offset=page.offset
    )


@router.get(
    "/me/workout-assignments/{assignment_id}",
    response_model=MyAssignmentDetailOut,
    responses=error_responses(401, 403, 404),
    summary="One of my assignments with the exact assigned plan version",
)
async def my_assignment(
    assignment_id: uuid.UUID, ctx: SelfWorkouts, db: DbSession
) -> MyAssignmentDetailOut:
    member = await self_member(db, ctx)
    actor = await service.actor_for(db, ctx)
    row = await service.get_row(db, actor=actor, assignment_id=assignment_id, member_id=member.id)
    version = row[3]
    content = await version_out(db, ctx, version, None)
    # Members see the programme as published; staff-written status reasons and history are
    # not included (see MyAssignmentOut).
    return MyAssignmentDetailOut(**my_out(row).model_dump(), plan_version=content)
