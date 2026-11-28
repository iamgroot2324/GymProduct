"""Trainer management (Milestone 5): profiles, invitations/account linking, status, photo,
availability, time off, trainer-member assignments, statistics and the trainer's own view.

The gym in the URL is only a selector: every route resolves the caller's membership (404 for
other gyms), checks a permission, and RLS limits queries to that gym.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Query, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    DbSession,
    EmailSenderDep,
    GymReader,
    PaginationDep,
    RateLimiterDep,
    RequestMetaDep,
    SettingsDep,
    TrainersManager,
    TrainersReader,
)
from app.core.rbac import GymRole
from app.models import EmploymentStatus, Member, TrainerMember, TrainerProfile
from app.schemas.common import Page, error_responses
from app.schemas.trainer import (
    AvailabilityOut,
    AvailabilitySlotOut,
    AvailabilityUpdate,
    LinkedMemberOut,
    StatusEventOut,
    TimeOffCreate,
    TimeOffOut,
    TrainerAccountOut,
    TrainerCreate,
    TrainerDashboard,
    TrainerInviteOut,
    TrainerMemberLinkCreate,
    TrainerMemberLinkEnd,
    TrainerMemberLinkOut,
    TrainerOut,
    TrainerStats,
    TrainerStatusChange,
    TrainerUpdate,
    UpcomingSessionOut,
)
from app.services import trainers as service
from app.services.email import build_invitation_email, send_email_safely
from app.services.members import MAX_PHOTO_BYTES, get_member
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}", tags=["trainers"])

Sort = Literal["name", "-name", "joining_date", "-joining_date", "created_at", "-created_at"]


async def _present_many(db: AsyncSession, trainers: list[TrainerProfile]) -> list[TrainerOut]:
    if not trainers:
        return []
    states = await service.account_states(db, trainers)
    counts = await service.active_member_counts(db, trainers[0].gym_id, [t.id for t in trainers])
    return [
        TrainerOut(
            id=t.id,
            full_name=t.full_name,
            email=t.email,
            phone=t.phone,
            specializations=list(t.specializations or []),
            qualifications=list(t.qualifications or []),
            experience_years=t.experience_years,
            bio=t.bio,
            employment_status=EmploymentStatus(t.employment_status),
            joining_date=t.joining_date,
            has_photo=t.has_photo,
            account=TrainerAccountOut(
                state=states[t.id].state,  # type: ignore[arg-type]
                membership_status=states[t.id].membership_status,
                invitation_status=states[t.id].invitation_status,
                invitation_expires_at=states[t.id].invitation_expires_at,
            ),
            active_members=counts.get(t.id, 0),
            created_at=t.created_at,
            updated_at=t.updated_at,
        )
        for t in trainers
    ]


async def _present(db: AsyncSession, trainer: TrainerProfile) -> TrainerOut:
    return (await _present_many(db, [trainer]))[0]


def _link_out(link: TrainerMember, trainer: TrainerProfile, member: Member) -> TrainerMemberLinkOut:
    return TrainerMemberLinkOut(
        id=link.id,
        trainer_id=trainer.id,
        trainer_name=trainer.full_name,
        member=LinkedMemberOut(
            id=member.id,
            member_code=member.member_code,
            full_name=member.full_name,
            status=member.status,
            has_photo=member.has_photo,
        ),
        status=link.status,  # type: ignore[arg-type]
        started_at=link.started_at,
        ended_at=link.ended_at,
        end_reason=link.end_reason,
    )


async def _dashboard(db: AsyncSession, trainer: TrainerProfile) -> TrainerDashboard:
    upcoming = await service.next_sessions(db, trainer=trainer)
    return TrainerDashboard(
        trainer=await _present(db, trainer),
        stats=TrainerStats(**await service.stats(db, trainer=trainer)),
        next_sessions=[
            UpcomingSessionOut(
                id=s.id,
                starts_at=s.starts_at,
                ends_at=s.ends_at,
                member_id=m.id,
                member_name=m.full_name,
            )
            for s, m in upcoming
        ],
    )


async def _availability_out(
    db: AsyncSession, ctx: GymContext, trainer: TrainerProfile
) -> AvailabilityOut:
    slots = await service.get_availability(db, trainer=trainer)
    return AvailabilityOut(
        timezone=ctx.gym.timezone,
        slots=[AvailabilitySlotOut.model_validate(s, from_attributes=True) for s in slots],
    )


# --- Profiles -----------------------------------------------------------------------------------


@router.get(
    "/trainers",
    response_model=Page[TrainerOut],
    responses=error_responses(401, 403, 404),
    summary="List trainers (search, filter, sort, paginate)",
)
async def list_trainers(
    ctx: TrainersReader,
    db: DbSession,
    page: PaginationDep,
    q: Annotated[str | None, Query(max_length=100, description="Name or email.")] = None,
    status_filter: Annotated[EmploymentStatus | None, Query(alias="status")] = None,
    specialization: Annotated[str | None, Query(max_length=100)] = None,
    sort: Sort = "name",
) -> Page[TrainerOut]:
    rows, total = await service.list_trainers(
        db,
        ctx=ctx,
        query=service.TrainerQuery(
            q=q,
            status=status_filter,
            specialization=specialization,
            sort=sort,
            limit=page.limit,
            offset=page.offset,
        ),
    )
    return Page[TrainerOut](
        items=await _present_many(db, rows), total=total, limit=page.limit, offset=page.offset
    )


@router.post(
    "/trainers",
    status_code=status.HTTP_201_CREATED,
    response_model=TrainerOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Create a trainer profile (links an existing trainer login with the same email)",
)
async def create_trainer(
    payload: TrainerCreate, ctx: TrainersManager, db: DbSession, meta: RequestMetaDep
) -> TrainerOut:
    data = payload.model_dump(mode="json")
    data["joining_date"] = payload.joining_date
    trainer = await service.create_trainer(db, ctx=ctx, data=data, meta=meta)
    return await _present(db, trainer)


@router.get(
    "/trainers/{trainer_id}",
    response_model=TrainerOut,
    responses=error_responses(401, 403, 404),
    summary="Trainer profile (staff with trainers:read, or the trainer themself)",
)
async def get_trainer(trainer_id: uuid.UUID, ctx: GymReader, db: DbSession) -> TrainerOut:
    trainer = await service.load_for_read(db, ctx, trainer_id)
    return await _present(db, trainer)


@router.patch(
    "/trainers/{trainer_id}",
    response_model=TrainerOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Update a trainer profile (partial)",
)
async def update_trainer(
    trainer_id: uuid.UUID,
    payload: TrainerUpdate,
    ctx: TrainersManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> TrainerOut:
    changes = payload.model_dump(mode="json", exclude_unset=True)
    if "joining_date" in changes:
        changes["joining_date"] = payload.joining_date
    trainer = await service.update_trainer(
        db, ctx=ctx, trainer_id=trainer_id, changes=changes, meta=meta
    )
    return await _present(db, trainer)


@router.post(
    "/trainers/{trainer_id}/status",
    response_model=TrainerOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Activate, suspend or deactivate a trainer (reason required to suspend/deactivate)",
)
async def change_status(
    trainer_id: uuid.UUID,
    payload: TrainerStatusChange,
    ctx: TrainersManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> TrainerOut:
    trainer = await service.change_status(
        db, ctx=ctx, trainer_id=trainer_id, status=payload.status, reason=payload.reason, meta=meta
    )
    return await _present(db, trainer)


@router.get(
    "/trainers/{trainer_id}/status-history",
    response_model=list[StatusEventOut],
    responses=error_responses(401, 403, 404),
    summary="Employment-status history",
)
async def status_history(
    trainer_id: uuid.UUID, ctx: TrainersReader, db: DbSession
) -> list[StatusEventOut]:
    trainer = await service.get_trainer(db, ctx=ctx, trainer_id=trainer_id)
    return [
        StatusEventOut(
            id=e.id,
            from_status=e.from_status,
            to_status=e.to_status,
            reason=e.reason,
            actor_name=u.full_name if u else None,
            occurred_at=e.occurred_at,
        )
        for e, u in await service.status_history(db, trainer=trainer)
    ]


@router.post(
    "/trainers/{trainer_id}/invitation",
    status_code=status.HTTP_201_CREATED,
    response_model=TrainerInviteOut,
    responses=error_responses(401, 403, 404, 409, 429),
    summary="Invite the trainer to create a login linked to this profile",
)
async def invite_trainer(
    trainer_id: uuid.UUID,
    ctx: TrainersManager,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
    email_sender: EmailSenderDep,
    background_tasks: BackgroundTasks,
) -> TrainerInviteOut:
    await limiter.hit(
        "invitation-create", str(ctx.user.id), settings.rate_limit("invitation_create")
    )
    invitation, raw_token = await service.invite_trainer(
        db, ctx=ctx, trainer_id=trainer_id, settings=settings, meta=meta
    )
    invite_url = f"{settings.web_app_url}/invite?token={raw_token}"
    delivery: Literal["queued", "disabled"] = "disabled"
    if email_sender is not None:
        message = build_invitation_email(
            to=invitation.email,
            gym_name=ctx.gym.name,
            inviter_name=ctx.user.full_name,
            role=GymRole.TRAINER,
            invite_url=invite_url,
            expires_at=invitation.expires_at,
        )
        background_tasks.add_task(send_email_safely, email_sender, message)
        delivery = "queued"
    return TrainerInviteOut(
        invite_url=invite_url,
        email=invitation.email,
        email_delivery=delivery,
        expires_at=invitation.expires_at,
    )


# --- Photo --------------------------------------------------------------------------------------


@router.put(
    "/trainers/{trainer_id}/photo",
    response_model=TrainerOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Upload a profile photo (JPEG, PNG or WebP, max 2 MB)",
)
async def upload_photo(
    trainer_id: uuid.UUID,
    file: UploadFile,
    ctx: TrainersManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> TrainerOut:
    data = await file.read(MAX_PHOTO_BYTES + 1)  # never buffer more than the limit
    trainer = await service.set_photo(db, ctx=ctx, trainer_id=trainer_id, data=data, meta=meta)
    return await _present(db, trainer)


@router.get(
    "/trainers/{trainer_id}/photo",
    response_class=Response,
    responses={200: {"content": {"image/*": {}}}, **error_responses(401, 403, 404)},
    summary="Download the profile photo",
)
async def get_photo(trainer_id: uuid.UUID, ctx: GymReader, db: DbSession) -> Response:
    trainer = await service.load_for_read(db, ctx, trainer_id)
    photo = await service.get_photo(db, trainer=trainer)
    return Response(
        content=photo.data,
        media_type=photo.content_type,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.delete(
    "/trainers/{trainer_id}/photo",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401, 403, 404),
    summary="Remove the profile photo",
)
async def delete_photo(
    trainer_id: uuid.UUID, ctx: TrainersManager, db: DbSession, meta: RequestMetaDep
) -> Response:
    await service.delete_photo(db, ctx=ctx, trainer_id=trainer_id, meta=meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Availability & time off ------------------------------------------------------------------


@router.get(
    "/trainers/{trainer_id}/availability",
    response_model=AvailabilityOut,
    responses=error_responses(401, 403, 404),
    summary="Weekly working hours (gym-local times)",
)
async def get_availability(trainer_id: uuid.UUID, ctx: GymReader, db: DbSession) -> AvailabilityOut:
    trainer = await service.load_for_read(db, ctx, trainer_id)
    return await _availability_out(db, ctx, trainer)


@router.put(
    "/trainers/{trainer_id}/availability",
    response_model=AvailabilityOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Replace weekly working hours (managers, or the trainer themself)",
)
async def put_availability(
    trainer_id: uuid.UUID,
    payload: AvailabilityUpdate,
    ctx: GymReader,
    db: DbSession,
    meta: RequestMetaDep,
) -> AvailabilityOut:
    trainer = await service.replace_availability(
        db,
        ctx=ctx,
        trainer_id=trainer_id,
        slots=[s.model_dump() for s in payload.slots],
        meta=meta,
    )
    return await _availability_out(db, ctx, trainer)


@router.get(
    "/trainers/{trainer_id}/time-off",
    response_model=list[TimeOffOut],
    responses=error_responses(401, 403, 404),
    summary="Unavailable periods (upcoming by default)",
)
async def list_time_off(
    trainer_id: uuid.UUID, ctx: GymReader, db: DbSession, include_past: bool = False
) -> list[TimeOffOut]:
    trainer = await service.load_for_read(db, ctx, trainer_id)
    entries = await service.list_time_off(db, trainer=trainer, include_past=include_past)
    return [TimeOffOut.model_validate(e, from_attributes=True) for e in entries]


@router.post(
    "/trainers/{trainer_id}/time-off",
    status_code=status.HTTP_201_CREATED,
    response_model=TimeOffOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Add an unavailable period (managers, or the trainer themself)",
)
async def add_time_off(
    trainer_id: uuid.UUID,
    payload: TimeOffCreate,
    ctx: GymReader,
    db: DbSession,
    meta: RequestMetaDep,
) -> TimeOffOut:
    entry = await service.add_time_off(
        db,
        ctx=ctx,
        trainer_id=trainer_id,
        starts_at=payload.starts_at,
        ends_at=payload.ends_at,
        reason=payload.reason,
        meta=meta,
    )
    return TimeOffOut.model_validate(entry, from_attributes=True)


@router.delete(
    "/trainers/{trainer_id}/time-off/{time_off_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401, 403, 404),
    summary="Remove an unavailable period",
)
async def remove_time_off(
    trainer_id: uuid.UUID,
    time_off_id: uuid.UUID,
    ctx: GymReader,
    db: DbSession,
    meta: RequestMetaDep,
) -> Response:
    await service.remove_time_off(
        db, ctx=ctx, trainer_id=trainer_id, time_off_id=time_off_id, meta=meta
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Trainer-member assignments -----------------------------------------------------------------


@router.get(
    "/trainers/{trainer_id}/members",
    response_model=Page[TrainerMemberLinkOut],
    responses=error_responses(401, 403, 404),
    summary="Members assigned to the trainer (with history if include_ended)",
)
async def list_trainer_members(
    trainer_id: uuid.UUID,
    ctx: GymReader,
    db: DbSession,
    page: PaginationDep,
    include_ended: bool = False,
) -> Page[TrainerMemberLinkOut]:
    trainer = await service.load_for_read(db, ctx, trainer_id)
    rows, total = await service.list_links(
        db,
        ctx=ctx,
        trainer_id=trainer.id,
        include_ended=include_ended,
        limit=page.limit,
        offset=page.offset,
    )
    return Page[TrainerMemberLinkOut](
        items=[_link_out(*row) for row in rows], total=total, limit=page.limit, offset=page.offset
    )


@router.post(
    "/trainers/{trainer_id}/members",
    status_code=status.HTTP_201_CREATED,
    response_model=TrainerMemberLinkOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Assign a member to the trainer",
)
async def link_member(
    trainer_id: uuid.UUID,
    payload: TrainerMemberLinkCreate,
    ctx: TrainersManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> TrainerMemberLinkOut:
    link = await service.link_member(
        db, ctx=ctx, trainer_id=trainer_id, member_id=payload.member_id, meta=meta
    )
    rows, _ = await service.list_links(db, ctx=ctx, trainer_id=trainer_id, member_id=link.member_id)
    return _link_out(*rows[0])


@router.post(
    "/trainers/{trainer_id}/members/{link_id}/end",
    response_model=TrainerMemberLinkOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="End a member assignment (kept in history with the reason)",
)
async def end_link(
    trainer_id: uuid.UUID,
    link_id: uuid.UUID,
    payload: TrainerMemberLinkEnd,
    ctx: TrainersManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> TrainerMemberLinkOut:
    link = await service.end_link(
        db, ctx=ctx, trainer_id=trainer_id, link_id=link_id, reason=payload.reason, meta=meta
    )
    trainer = await service.get_trainer(db, ctx=ctx, trainer_id=trainer_id)
    member = await get_member(db, ctx=ctx, member_id=link.member_id)
    return _link_out(link, trainer, member)


@router.get(
    "/members/{member_id}/trainers",
    response_model=list[TrainerMemberLinkOut],
    responses=error_responses(401, 403, 404),
    summary="Trainers assigned to a member (with history if include_ended)",
)
async def list_member_trainers(
    member_id: uuid.UUID, ctx: TrainersReader, db: DbSession, include_ended: bool = False
) -> list[TrainerMemberLinkOut]:
    rows, _ = await service.list_links(
        db, ctx=ctx, member_id=member_id, include_ended=include_ended
    )
    return [_link_out(*row) for row in rows]


# --- Statistics & the trainer's own view ------------------------------------------------------


@router.get(
    "/trainers/{trainer_id}/dashboard",
    response_model=TrainerDashboard,
    responses=error_responses(401, 403, 404),
    summary="Trainer workload statistics and next sessions",
)
async def trainer_dashboard(
    trainer_id: uuid.UUID, ctx: GymReader, db: DbSession
) -> TrainerDashboard:
    trainer = await service.load_for_read(db, ctx, trainer_id)
    return await _dashboard(db, trainer)


@router.get(
    "/me/trainer",
    response_model=TrainerDashboard,
    responses=error_responses(401, 403, 404),
    summary="My trainer profile, statistics and next sessions (trainer logins)",
)
async def my_trainer_dashboard(ctx: GymReader, db: DbSession) -> TrainerDashboard:
    trainer = await service.self_trainer(db, ctx)
    return await _dashboard(db, trainer)
