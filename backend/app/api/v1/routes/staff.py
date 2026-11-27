from __future__ import annotations

import uuid

from fastapi import APIRouter, Response, status

from app.api.deps import DbSession, PaginationDep, RequestMetaDep, StaffManager, StaffReader
from app.api.presenters import staff_member_out
from app.schemas.common import Page, error_responses
from app.schemas.staff import StaffMemberOut, StaffUpdateRequest
from app.services import staff as staff_service

router = APIRouter(prefix="/gyms/{gym_id}/staff", tags=["Staff"])


@router.get(
    "",
    response_model=Page[StaffMemberOut],
    responses=error_responses(401, 403, 404),
    summary="List the gym's team (owner, manager, receptionist)",
)
async def list_staff(ctx: StaffReader, db: DbSession, page: PaginationDep) -> Page[StaffMemberOut]:
    rows, total = await staff_service.list_staff(
        db, gym_id=ctx.gym.id, limit=page.limit, offset=page.offset
    )
    return Page[StaffMemberOut](
        items=[staff_member_out(m, u) for m, u in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.patch(
    "/{membership_id}",
    response_model=StaffMemberOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Change a staff member's role or suspend/reactivate them (owner, manager)",
)
async def update_staff_member(
    membership_id: uuid.UUID,
    payload: StaffUpdateRequest,
    ctx: StaffManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> StaffMemberOut:
    membership, user = await staff_service.update_staff_member(
        db,
        ctx=ctx,
        membership_id=membership_id,
        role=payload.role,
        status=payload.status,
        meta=meta,
    )
    return staff_member_out(membership, user)


@router.delete(
    "/{membership_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401, 403, 404),
    summary="Remove a staff member from the gym (owner, manager)",
)
async def remove_staff_member(
    membership_id: uuid.UUID, ctx: StaffManager, db: DbSession, meta: RequestMetaDep
) -> Response:
    await staff_service.remove_staff_member(db, ctx=ctx, membership_id=membership_id, meta=meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
