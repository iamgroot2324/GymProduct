from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import CurrentAuth, DbSession, GymEditor, GymReader, RequestMetaDep
from app.api.presenters import membership_out
from app.schemas.common import error_responses
from app.schemas.gym import GymOut, GymUpdate, MembershipOut
from app.services import gyms as gym_service

router = APIRouter(prefix="/gyms", tags=["Gyms"])


@router.get(
    "",
    response_model=list[MembershipOut],
    responses=error_responses(401),
    summary="Gyms the current user belongs to, with role and permissions",
)
async def list_my_gyms(auth: CurrentAuth, db: DbSession) -> list[MembershipOut]:
    rows = await gym_service.list_user_memberships(db, user_id=auth.user.id)
    return [membership_out(membership, gym) for membership, gym in rows]


@router.get(
    "/{gym_id}",
    response_model=GymOut,
    responses=error_responses(401, 403, 404),
    summary="Gym profile (any active member)",
)
async def get_gym(ctx: GymReader) -> GymOut:
    return GymOut.model_validate(ctx.gym)


@router.patch(
    "/{gym_id}",
    response_model=GymOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Update the gym profile (owner, manager)",
)
async def update_gym(
    payload: GymUpdate, ctx: GymEditor, db: DbSession, meta: RequestMetaDep
) -> GymOut:
    gym = await gym_service.update_gym(db, gym=ctx.gym, actor=ctx.user, changes=payload, meta=meta)
    return GymOut.model_validate(gym)
