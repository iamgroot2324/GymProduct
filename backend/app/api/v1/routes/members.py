from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Response, UploadFile, status

from app.api.deps import (
    DbSession,
    MembersCreator,
    MembersEditor,
    MembersReader,
    MemberStatusManager,
    PaginationDep,
    RequestMetaDep,
    SubscriptionsCreator,
    SubscriptionsReader,
)
from app.api.presenters import member_out, subscription_out
from app.models import MemberStatus
from app.schemas.common import Page, error_responses
from app.schemas.member import (
    MemberCreate,
    MemberOut,
    MembershipFilter,
    MemberSort,
    MemberStats,
    MemberStatusUpdate,
    MemberUpdate,
)
from app.schemas.subscription import SubscriptionCreate, SubscriptionOut
from app.services import members as member_service
from app.services import subscriptions as subscription_service
from app.services.members import MAX_PHOTO_BYTES, MemberListQuery, gym_today
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}/members", tags=["Members"])


async def _present(db: DbSession, ctx: GymContext, member_id: uuid.UUID) -> MemberOut:
    member = await member_service.get_member(db, ctx=ctx, member_id=member_id)
    summaries = await member_service.membership_summaries(db, ctx=ctx, member_ids=[member.id])
    return member_out(member, summaries[member.id], ctx)


@router.get(
    "/stats",
    response_model=MemberStats,
    responses=error_responses(401, 403, 404),
    summary="Member and membership counts for the dashboard",
)
async def member_stats(ctx: MembersReader, db: DbSession) -> MemberStats:
    return MemberStats(**await member_service.member_stats(db, ctx=ctx))


@router.get(
    "",
    response_model=Page[MemberOut],
    responses=error_responses(401, 403, 404, 422),
    summary="List/search members (name, code; email and phone for roles that can see them)",
)
async def list_members(
    ctx: MembersReader,
    db: DbSession,
    page: PaginationDep,
    q: Annotated[str | None, Query(max_length=100, description="Search text")] = None,
    status_filter: Annotated[MemberStatus | None, Query(alias="status")] = None,
    joined_from: date | None = None,
    joined_to: date | None = None,
    membership: MembershipFilter | None = None,
    sort: MemberSort = "-created_at",
) -> Page[MemberOut]:
    members, total = await member_service.list_members(
        db,
        ctx=ctx,
        query=MemberListQuery(
            q=q,
            status=status_filter,
            joined_from=joined_from,
            joined_to=joined_to,
            membership=membership,
            sort=sort,
            limit=page.limit,
            offset=page.offset,
        ),
    )
    summaries = await member_service.membership_summaries(
        db, ctx=ctx, member_ids=[m.id for m in members]
    )
    return Page[MemberOut](
        items=[member_out(m, summaries[m.id], ctx) for m in members],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=MemberOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Register a member (code generated unless a custom one is given)",
)
async def create_member(
    payload: MemberCreate, ctx: MembersCreator, db: DbSession, meta: RequestMetaDep
) -> MemberOut:
    member = await member_service.create_member(db, ctx=ctx, data=payload, meta=meta)
    return await _present(db, ctx, member.id)


@router.get(
    "/{member_id}",
    response_model=MemberOut,
    responses=error_responses(401, 403, 404),
    summary="Member details with current membership",
)
async def get_member(member_id: uuid.UUID, ctx: MembersReader, db: DbSession) -> MemberOut:
    return await _present(db, ctx, member_id)


@router.patch(
    "/{member_id}",
    response_model=MemberOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Update member details (notes require members:notes)",
)
async def update_member(
    member_id: uuid.UUID,
    payload: MemberUpdate,
    ctx: MembersEditor,
    db: DbSession,
    meta: RequestMetaDep,
) -> MemberOut:
    await member_service.update_member(db, ctx=ctx, member_id=member_id, data=payload, meta=meta)
    return await _present(db, ctx, member_id)


@router.post(
    "/{member_id}/status",
    response_model=MemberOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Activate, deactivate or suspend a member (owner, manager)",
)
async def change_member_status(
    member_id: uuid.UUID,
    payload: MemberStatusUpdate,
    ctx: MemberStatusManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> MemberOut:
    await member_service.change_member_status(
        db, ctx=ctx, member_id=member_id, status=payload.status, reason=payload.reason, meta=meta
    )
    return await _present(db, ctx, member_id)


@router.put(
    "/{member_id}/photo",
    response_model=MemberOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Upload a profile photo (JPEG, PNG or WebP, max 2 MB)",
)
async def upload_photo(
    member_id: uuid.UUID, file: UploadFile, ctx: MembersEditor, db: DbSession, meta: RequestMetaDep
) -> MemberOut:
    data = await file.read(MAX_PHOTO_BYTES + 1)  # never buffer more than the limit
    await member_service.set_member_photo(db, ctx=ctx, member_id=member_id, data=data, meta=meta)
    return await _present(db, ctx, member_id)


@router.get(
    "/{member_id}/photo",
    response_class=Response,
    responses={
        200: {"content": {"image/jpeg": {}, "image/png": {}, "image/webp": {}}},
        **error_responses(401, 403, 404),
    },
    summary="Download the profile photo",
)
async def get_photo(member_id: uuid.UUID, ctx: MembersReader, db: DbSession) -> Response:
    photo = await member_service.get_member_photo(db, ctx=ctx, member_id=member_id)
    return Response(
        content=photo.data,
        media_type=photo.content_type,
        headers={"Cache-Control": "private, no-store", "Content-Disposition": "inline"},
    )


@router.delete(
    "/{member_id}/photo",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401, 403, 404),
    summary="Remove the profile photo",
)
async def delete_photo(
    member_id: uuid.UUID, ctx: MembersEditor, db: DbSession, meta: RequestMetaDep
) -> Response:
    await member_service.delete_member_photo(db, ctx=ctx, member_id=member_id, meta=meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{member_id}/subscriptions",
    response_model=list[SubscriptionOut],
    responses=error_responses(401, 403, 404),
    summary="Subscription history of a member, newest first",
)
async def member_subscriptions(
    member_id: uuid.UUID, ctx: SubscriptionsReader, db: DbSession
) -> list[SubscriptionOut]:
    history, member = await subscription_service.member_history(db, ctx=ctx, member_id=member_id)
    today = gym_today(ctx.gym)
    return [subscription_out(s, member, today=today) for s in history]


@router.post(
    "/{member_id}/subscriptions",
    status_code=status.HTTP_201_CREATED,
    response_model=SubscriptionOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Assign a membership plan to a member (created unpaid)",
)
async def assign_plan(
    member_id: uuid.UUID,
    payload: SubscriptionCreate,
    ctx: SubscriptionsCreator,
    db: DbSession,
    meta: RequestMetaDep,
) -> SubscriptionOut:
    subscription, member = await subscription_service.assign_plan(
        db,
        ctx=ctx,
        member_id=member_id,
        plan_id=payload.plan_id,
        start_date=payload.start_date,
        discount=payload.discount_amount or Decimal("0.00"),
        meta=meta,
    )
    return subscription_out(subscription, member, today=gym_today(ctx.gym))
