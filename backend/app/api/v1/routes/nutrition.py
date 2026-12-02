"""AI Nutrition Assistant: the caller's own nutrition preferences (Milestone 6, Stage 6).

Chat itself reuses the Stage 1 conversation API with `feature: "nutrition"`. These endpoints
manage only the caller's own profile (`/me`); there is deliberately no staff endpoint - the
rows are owner-only under RLS. Values are used by the assistant only with personal-data
consent. Audit records that the profile changed, never its contents.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import delete, select

from app.api.deps import DbSession, RequestMetaDep, require_permission
from app.core.rbac import Permission
from app.models import AiNutritionProfile, AuditAction
from app.models.nutrition import DietaryPattern, NutritionGoal
from app.schemas.common import RequestSchema, error_responses
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext

AiUser = Annotated[GymContext, Depends(require_permission(Permission.AI_USE))]
router = APIRouter(prefix="/gyms/{gym_id}/me/ai", tags=["ai nutrition"])

Item = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class NutritionProfileIn(RequestSchema):
    goal: NutritionGoal | None = None
    dietary_pattern: DietaryPattern | None = None
    restrictions: list[Item] = Field(default_factory=list, max_length=10)
    allergies: list[Item] = Field(
        default_factory=list,
        max_length=10,
        description="Self-reported. The assistant never treats a food as safe for an allergy.",
    )
    dislikes: list[Item] = Field(default_factory=list, max_length=20)
    meals_per_day: int | None = Field(default=None, ge=1, le=8)


class NutritionProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    goal: str | None = None
    dietary_pattern: str | None = None
    restrictions: list[str] = Field(default_factory=list)
    allergies: list[str] = Field(default_factory=list)
    dislikes: list[str] = Field(default_factory=list)
    meals_per_day: int | None = None
    updated_at: datetime | None = None


async def _get(db: DbSession, ctx: GymContext) -> AiNutritionProfile | None:
    return await db.scalar(
        select(AiNutritionProfile).where(
            AiNutritionProfile.gym_id == ctx.gym.id, AiNutritionProfile.user_id == ctx.user.id
        )
    )


def _audit(db: DbSession, ctx: GymContext, meta: RequestMetaDep, deleted: bool) -> None:
    record_audit_event(
        db,
        action=AuditAction.AI_NUTRITION_PROFILE_UPDATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="user",
        target_id=ctx.user.id,
        details={"deleted": deleted},
    )


@router.get(
    "/nutrition-profile",
    response_model=NutritionProfileOut,
    responses=error_responses(401, 403, 404),
    summary="My nutrition preferences (used by the AI only with personal-data consent)",
)
async def get_profile(ctx: AiUser, db: DbSession) -> NutritionProfileOut:
    row = await _get(db, ctx)
    return NutritionProfileOut.model_validate(row) if row else NutritionProfileOut()


@router.put(
    "/nutrition-profile",
    response_model=NutritionProfileOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Save my nutrition preferences",
)
async def put_profile(
    payload: NutritionProfileIn, ctx: AiUser, db: DbSession, meta: RequestMetaDep
) -> NutritionProfileOut:
    row = await _get(db, ctx)
    if row is None:
        row = AiNutritionProfile(gym_id=ctx.gym.id, user_id=ctx.user.id)
        db.add(row)
    row.goal = payload.goal.value if payload.goal else None
    row.dietary_pattern = payload.dietary_pattern.value if payload.dietary_pattern else None
    row.restrictions = sorted(set(payload.restrictions))
    row.allergies = sorted(set(payload.allergies))
    row.dislikes = sorted(set(payload.dislikes))
    row.meals_per_day = payload.meals_per_day
    _audit(db, ctx, meta, deleted=False)
    await db.commit()
    await db.refresh(row)
    return NutritionProfileOut.model_validate(row)


@router.delete(
    "/nutrition-profile",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401, 403, 404),
    summary="Delete my nutrition preferences",
)
async def delete_profile(ctx: AiUser, db: DbSession, meta: RequestMetaDep) -> Response:
    await db.execute(
        delete(AiNutritionProfile).where(
            AiNutritionProfile.gym_id == ctx.gym.id, AiNutritionProfile.user_id == ctx.user.id
        )
    )
    _audit(db, ctx, meta, deleted=True)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
