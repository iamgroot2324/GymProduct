from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Query, status

from app.api.deps import (
    CurrentAuth,
    DbSession,
    EmailSenderDep,
    PaginationDep,
    RateLimiterDep,
    RequestMetaDep,
    SettingsDep,
    StaffInviter,
)
from app.api.presenters import invitation_out, membership_out
from app.core.rbac import GymRole
from app.db.base import utcnow
from app.models import InvitationStatus
from app.schemas.common import Page, error_responses
from app.schemas.gym import GymSummary
from app.schemas.invitation import (
    InvitationAcceptResponse,
    InvitationCreatedResponse,
    InvitationCreateRequest,
    InvitationOut,
    InvitationPreviewResponse,
    InvitationTokenRequest,
)
from app.services import invitations as invitation_service
from app.services.email import build_invitation_email, send_email_safely

gym_router = APIRouter(prefix="/gyms/{gym_id}/invitations", tags=["Staff invitations"])
public_router = APIRouter(prefix="/invitations", tags=["Staff invitations"])


@gym_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=InvitationCreatedResponse,
    responses=error_responses(401, 403, 404, 409, 422, 429),
    summary="Invite someone to join the gym's staff (owner, manager)",
)
async def create_invitation(
    payload: InvitationCreateRequest,
    ctx: StaffInviter,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
    email_sender: EmailSenderDep,
    background_tasks: BackgroundTasks,
) -> InvitationCreatedResponse:
    await limiter.hit(
        "invitation-create", str(ctx.user.id), settings.rate_limit("invitation_create")
    )
    invitation, raw_token = await invitation_service.create_invitation(
        db, ctx=ctx, email=payload.email, role=payload.role, meta=meta, settings=settings
    )
    invite_url = f"{settings.web_app_url}/invite?token={raw_token}"
    delivery: Literal["queued", "disabled"] = "disabled"
    if email_sender is not None:
        message = build_invitation_email(
            to=invitation.email,
            gym_name=ctx.gym.name,
            inviter_name=ctx.user.full_name,
            role=GymRole(invitation.role),
            invite_url=invite_url,
            expires_at=invitation.expires_at,
        )
        background_tasks.add_task(send_email_safely, email_sender, message)
        delivery = "queued"
    return InvitationCreatedResponse(
        invitation=invitation_out(invitation, ctx.user, now=utcnow()),
        invite_url=invite_url,
        email_delivery=delivery,
    )


@gym_router.get(
    "",
    response_model=Page[InvitationOut],
    responses=error_responses(401, 403, 404),
    summary="List the gym's staff invitations (owner, manager)",
)
async def list_invitations(
    ctx: StaffInviter,
    db: DbSession,
    page: PaginationDep,
    status_filter: Annotated[InvitationStatus | None, Query(alias="status")] = None,
) -> Page[InvitationOut]:
    now = utcnow()
    rows, total = await invitation_service.list_invitations(
        db, gym_id=ctx.gym.id, status=status_filter, limit=page.limit, offset=page.offset, now=now
    )
    return Page[InvitationOut](
        items=[invitation_out(inv, inviter, now=now) for inv, inviter in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@gym_router.post(
    "/{invitation_id}/revoke",
    response_model=InvitationOut,
    responses=error_responses(401, 403, 404, 409),
    summary="Revoke a pending invitation (owner, manager)",
)
async def revoke_invitation(
    invitation_id: uuid.UUID, ctx: StaffInviter, db: DbSession, meta: RequestMetaDep
) -> InvitationOut:
    invitation, inviter = await invitation_service.revoke_invitation(
        db, ctx=ctx, invitation_id=invitation_id, meta=meta
    )
    return invitation_out(invitation, inviter, now=utcnow())


@public_router.post(
    "/preview",
    response_model=InvitationPreviewResponse,
    responses=error_responses(404, 422, 429),
    summary="Show who invited you and to which gym (no sign-in required)",
)
async def preview_invitation(
    payload: InvitationTokenRequest,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> InvitationPreviewResponse:
    await limiter.hit(
        "invitation-lookup", meta.ip_address, settings.rate_limit("invitation_lookup")
    )
    invitation, gym, inviter = await invitation_service.preview_invitation(
        db, raw_token=payload.token
    )
    return InvitationPreviewResponse(
        gym=GymSummary.model_validate(gym),
        email=invitation.email,
        role=GymRole(invitation.role),
        status=invitation.effective_status(utcnow()),
        expires_at=invitation.expires_at,
        invited_by_name=inviter.full_name if inviter else None,
    )


@public_router.post(
    "/accept",
    response_model=InvitationAcceptResponse,
    responses=error_responses(401, 403, 404, 409, 410, 422, 429),
    summary="Accept an invitation as the signed-in user (email must match)",
)
async def accept_invitation(
    payload: InvitationTokenRequest,
    auth: CurrentAuth,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> InvitationAcceptResponse:
    await limiter.hit(
        "invitation-lookup", meta.ip_address, settings.rate_limit("invitation_lookup")
    )
    membership, gym = await invitation_service.accept_invitation(
        db, user=auth.user, raw_token=payload.token, meta=meta
    )
    return InvitationAcceptResponse(membership=membership_out(membership, gym))
