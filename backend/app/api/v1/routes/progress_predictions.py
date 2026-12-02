"""Progress prediction API (Milestone 6, Stage 5).

* GET /me/progress-predictions - members, for themselves (member id from their membership).
* GET /members/{member_id}/progress-predictions - staff with workouts:read (trainers: linked
  members only). Both require the member's personal-data consent.
No body is accepted; the gym in the URL is only a selector checked against the membership.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import (
    DbSession,
    RateLimiterDep,
    RequestMetaDep,
    SelfWorkouts,
    SettingsDep,
    WorkoutsReader,
)
from app.core.errors import PermissionDeniedError
from app.core.rbac import Permission
from app.db.base import utcnow
from app.schemas.common import error_responses
from app.services import progress as service
from app.services import recommendations
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}", tags=["progress predictions"])
ERRORS = error_responses(401, 403, 404, 422, 429, 503)
Horizon = Annotated[int, Query(ge=1, le=12, description="Weeks to forecast (1-12).")]


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ValidationOut(_Out):
    method: str
    points: int
    model_mae: float
    baseline_mae: float
    trend_beats_baseline: bool


class HistoryPointOut(_Out):
    period: date
    value: float


class ForecastPointOut(_Out):
    period: date
    value: float
    low: float = Field(description="Lower end of a heuristic uncertainty range (see range_method).")
    high: float = Field(
        description="Upper end of a heuristic uncertainty range (see range_method)."
    )


class MetricOut(_Out):
    key: str
    name: str
    unit: str
    model: str
    trend_per_week: float
    confidence: str
    history: list[HistoryPointOut]
    forecast: list[ForecastPointOut]
    validation: ValidationOut
    range_method: str = Field(
        description="How low/high were computed. A heuristic range, not a calibrated interval."
    )
    supporting_data: str
    explanation: list[str]
    exercise_id: uuid.UUID | None


class GoalProgressOut(_Out):
    goal: str
    metric: str
    current: float
    projected: float
    target: float | None
    unit: str
    explanation: str


class PredictionOut(_Out):
    ai_generated: bool = True
    engine: str
    disclaimer: str
    horizon_weeks: int
    data_summary: dict[str, object]
    consistency: MetricOut | None
    volume: MetricOut | None
    strength: list[MetricOut]
    goal_progress: list[GoalProgressOut]
    insufficient: list[str]
    safety_notes: list[str]


async def _predict(
    ctx: GymContext,
    member_id: uuid.UUID,
    horizon: int,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> PredictionOut:
    if Permission.AI_USE not in ctx.permissions:
        raise PermissionDeniedError("AI features are not available for your role.")
    await limiter.hit("progress-prediction", str(ctx.user.id), settings.rate_limit("ai_request"))
    today = utcnow().astimezone(ZoneInfo(ctx.gym.timezone)).date()  # workout dates are local
    prediction = await service.predict_progress(
        db,
        ctx=ctx,
        settings=settings,
        meta=meta,
        member_id=member_id,
        horizon_weeks=horizon,
        today=today,
    )
    return PredictionOut.model_validate(prediction)


@router.get(
    "/me/progress-predictions",
    response_model=PredictionOut,
    responses=ERRORS,
    summary="Estimate my future progress from my logged workouts (needs personal-data consent)",
)
async def my_predictions(
    ctx: SelfWorkouts,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
    horizon_weeks: Horizon = 4,
) -> PredictionOut:
    member_id = recommendations.own_member_id(ctx)
    return await _predict(ctx, member_id, horizon_weeks, db, settings, limiter, meta)


@router.get(
    "/members/{member_id}/progress-predictions",
    response_model=PredictionOut,
    responses=ERRORS,
    summary="Estimate a member's progress (trainers: own members; needs member's consent)",
)
async def member_predictions(
    member_id: uuid.UUID,
    ctx: WorkoutsReader,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
    horizon_weeks: Horizon = 4,
) -> PredictionOut:
    target = await recommendations.staff_member_id(db, ctx, member_id)
    return await _predict(ctx, target, horizon_weeks, db, settings, limiter, meta)
