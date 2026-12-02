"""AI Trainer Assistant API (Milestone 6, Stage 7). Staff with workouts:read (owners,
managers, trainers - trainers only for linked members). The member is always resolved
through the caller's gym and links; bodies reject unknown fields. Chat (training Q&A with
the gym knowledge base) uses the Stage 1 conversation API with feature
"trainer_assistant"."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.ai import recommender as engine
from app.api.deps import DbSession, RateLimiterDep, RequestMetaDep, SettingsDep, WorkoutsReader
from app.api.v1.routes.progress_predictions import PredictionOut
from app.api.v1.routes.workout_recommendations import EquipmentName
from app.db.base import utcnow
from app.models.training import Difficulty, WorkoutGoal
from app.schemas.common import RequestSchema, error_responses
from app.services import trainer_assistant as service
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}/trainer-assistant", tags=["ai trainer assistant"])
ERRORS = error_responses(401, 403, 404, 422, 429, 503)


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class FactsOut(_Out):
    workouts_last_28: int
    planned_last_28: int | None
    adherence_pct: float | None
    last_workout: date | None
    active_plan: str | None
    plan_days_per_week: int | None
    sessions_missed_28: int
    sessions_cancelled_28: int
    weekly_completed: list[dict[str, Any]]
    skipped: list[dict[str, Any]]
    flags: list[str]


class RosterRowOut(_Out):
    member_id: uuid.UUID
    name: str
    consent: bool = Field(description="Member allows AI use of their workout data.")
    facts: FactsOut | None


class RosterOut(_Out):
    ai_generated: bool = True
    disclaimer: str
    generated_for: date
    summary: list[str]
    members: list[RosterRowOut]


class SuggestionOut(_Out):
    suggestion: str
    evidence: str


class MemberSummaryOut(_Out):
    ai_generated: bool = True
    disclaimer: str
    member_id: uuid.UUID
    name: str
    facts: FactsOut
    narrative: list[str]
    suggestions: list[SuggestionOut]
    progress: PredictionOut


class PlanSuggestionIn(RequestSchema):
    goal: WorkoutGoal | None = None
    experience_level: Difficulty | None = None
    available_equipment: list[EquipmentName] | None = Field(default=None, max_length=30)
    minutes: int = Field(default=60, ge=20, le=120)
    days_per_week: int = Field(default=3, ge=1, le=6)
    duration_weeks: int = Field(default=8, ge=1, le=52)


class PlanItemOut(_Out):
    exercise_id: uuid.UUID
    sets: int
    reps_min: int | None
    reps_max: int | None
    rest_seconds: int
    duration_seconds: int | None
    load_kg: str | None
    notes: str | None


class PlanDayOut(_Out):
    title: str
    is_rest_day: bool
    items: list[PlanItemOut]


class PlanDraftOut(_Out):
    name: str
    description: str
    goal: str
    difficulty: str
    duration_weeks: int
    days_per_week: int
    trainer_notes: str | None
    days: list[PlanDayOut]


class PlanSuggestionOut(_Out):
    ai_generated: bool = True
    requires_review: bool
    personalized: bool
    disclaimer: str
    reasons: list[str]
    plan: PlanDraftOut = Field(
        description="Same shape as the plan builder's create body; saving it creates a draft."
    )


def _today(ctx: GymContext) -> date:
    return utcnow().astimezone(ZoneInfo(ctx.gym.timezone)).date()


async def _limit(ctx: GymContext, limiter: RateLimiterDep, settings: SettingsDep) -> None:
    await limiter.hit("trainer-assistant", str(ctx.user.id), settings.rate_limit("ai_request"))


@router.get(
    "/report",
    response_model=RosterOut,
    responses=ERRORS,
    summary="Roster report of my members (trainers: linked members only)",
)
async def report(
    ctx: WorkoutsReader,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> RosterOut:
    await _limit(ctx, limiter, settings)
    data = await service.roster_report(db, ctx=ctx, settings=settings, meta=meta, today=_today(ctx))
    return RosterOut.model_validate(data)


@router.get(
    "/members/{member_id}/summary",
    response_model=MemberSummaryOut,
    responses=ERRORS,
    summary="Progress, adherence and plan suggestions for one member",
)
async def member_summary(
    member_id: uuid.UUID,
    ctx: WorkoutsReader,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> MemberSummaryOut:
    await _limit(ctx, limiter, settings)
    data = await service.member_summary(
        db, ctx=ctx, settings=settings, meta=meta, member_id=member_id, today=_today(ctx)
    )
    return MemberSummaryOut.model_validate(data)


async def _suggest(
    ctx: GymContext,
    member_id: uuid.UUID | None,
    payload: PlanSuggestionIn,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> PlanSuggestionOut:
    await _limit(ctx, limiter, settings)
    request = engine.Request(
        goal=payload.goal.value if payload.goal else None,
        level=payload.experience_level.value if payload.experience_level else None,
        equipment=frozenset(payload.available_equipment)
        if payload.available_equipment is not None
        else None,
        minutes=payload.minutes,
    )
    data = await service.plan_suggestion(
        db,
        ctx=ctx,
        settings=settings,
        meta=meta,
        member_id=member_id,
        request=request,
        days_per_week=payload.days_per_week,
        duration_weeks=payload.duration_weeks,
    )
    return PlanSuggestionOut.model_validate(data)


@router.post(
    "/plan-suggestions",
    response_model=PlanSuggestionOut,
    responses=ERRORS,
    summary="Draft a general workout plan for review (not saved)",
)
async def general_plan(
    payload: PlanSuggestionIn,
    ctx: WorkoutsReader,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> PlanSuggestionOut:
    return await _suggest(ctx, None, payload, db, settings, limiter, meta)


@router.post(
    "/members/{member_id}/plan-suggestions",
    response_model=PlanSuggestionOut,
    responses=ERRORS,
    summary="Draft a plan for a member for review (not saved)",
)
async def member_plan(
    member_id: uuid.UUID,
    payload: PlanSuggestionIn,
    ctx: WorkoutsReader,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> PlanSuggestionOut:
    return await _suggest(ctx, member_id, payload, db, settings, limiter, meta)
