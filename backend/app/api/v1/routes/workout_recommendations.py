"""Workout recommendation API (Milestone 6, Stage 4).

* /me/...: members, for themselves (member id from their membership, never from the client).
* /members/{member_id}/...: staff with workouts:read (trainers: linked members only, via the
  M5 `member_for_staff` rule); restrictions are edited with workouts:manage.
Request bodies reject unknown fields, so no gym or member id can be smuggled in.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.ai import recommender as engine
from app.ai.recommender import DISCLAIMER, ENGINE
from app.api.deps import (
    DbSession,
    RateLimiterDep,
    RequestMetaDep,
    SelfWorkouts,
    SettingsDep,
    WorkoutsManager,
    WorkoutsReader,
)
from app.core.errors import PermissionDeniedError
from app.core.rbac import Permission
from app.models.recommendation import MemberTrainingRestriction
from app.models.training import Difficulty, ExerciseCategory, ExerciseType, WorkoutGoal
from app.schemas.common import RequestSchema, error_responses
from app.services import recommendations as service
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}", tags=["workout recommendations"])
ERRORS = error_responses(401, 403, 404, 422, 429, 503)

EquipmentName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)
]


class RecommendationIn(RequestSchema):
    goal: WorkoutGoal | None = Field(default=None, description="Defaults to the current plan.")
    experience_level: Difficulty | None = None
    available_equipment: list[EquipmentName] | None = Field(
        default=None, max_length=30, description="Omit for a fully equipped gym."
    )
    minutes: int = Field(default=45, ge=20, le=120)
    focus: ExerciseCategory | None = None
    current_pain: bool = Field(
        default=False, description="True if you currently have pain or an injury."
    )


class StaffRecommendationIn(RecommendationIn):
    days_per_week: int | None = Field(default=None, ge=1, le=7)


class AlternativesIn(RequestSchema):
    exercise_id: uuid.UUID
    available_equipment: list[EquipmentName] | None = Field(default=None, max_length=30)
    experience_level: Difficulty | None = None


class RestrictionsIn(RequestSchema):
    avoid_categories: list[ExerciseCategory] = Field(default_factory=list, max_length=8)
    avoid_exercise_types: list[ExerciseType] = Field(default_factory=list, max_length=6)
    avoid_exercise_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    max_difficulty: Difficulty | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None = None


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PrescriptionOut(_Out):
    exercise_id: uuid.UUID
    name: str
    category: str
    exercise_type: str
    sets: int
    reps: str | None
    duration_minutes: int | None
    rest_seconds: int
    suggested_load_kg: Decimal | None
    progression: str | None
    substituted_for: str | None
    reasons: list[str]


class PlanSuggestionOut(_Out):
    plan_id: uuid.UUID
    name: str
    goal: str
    difficulty: str
    days_per_week: int
    duration_weeks: int
    score: int
    reasons: list[str]


class RecommendationOut(_Out):
    ai_generated: bool = True
    engine: str
    disclaimer: str
    goal: str
    level: str
    personalized: bool
    estimated_minutes: int
    warm_up: str | None
    cool_down: str | None
    exercises: list[PrescriptionOut]
    reasons: list[str]
    data_used: list[str]
    safety_notes: list[str]
    plan_suggestions: list[PlanSuggestionOut] = Field(default_factory=list)


class AlternativeOut(_Out):
    exercise_id: uuid.UUID
    name: str
    category: str
    equipment: list[str]
    similarity: float
    reasons: list[str]


class AlternativesOut(BaseModel):
    ai_generated: bool = True
    engine: str = ENGINE
    disclaimer: str = DISCLAIMER
    exercise_id: uuid.UUID
    exercise_name: str
    alternatives: list[AlternativeOut]


class RestrictionsOut(_Out):
    avoid_categories: list[str] = Field(default_factory=list)
    avoid_exercise_types: list[str] = Field(default_factory=list)
    avoid_exercise_ids: list[uuid.UUID] = Field(default_factory=list)
    max_difficulty: str | None = None
    note: str | None = None
    updated_at: datetime | None = None


def _restrictions_out(row: MemberTrainingRestriction | None) -> RestrictionsOut:
    return RestrictionsOut.model_validate(row) if row is not None else RestrictionsOut()


def _request(payload: RecommendationIn) -> engine.Request:
    return engine.Request(
        goal=payload.goal.value if payload.goal else None,
        level=payload.experience_level.value if payload.experience_level else None,
        equipment=frozenset(payload.available_equipment)
        if payload.available_equipment is not None
        else None,
        minutes=payload.minutes,
        focus=payload.focus.value if payload.focus else None,
        current_pain=payload.current_pain,
    )


def _require_ai_use(ctx: GymContext) -> None:
    if Permission.AI_USE not in ctx.permissions:
        raise PermissionDeniedError("AI features are not available for your role.")


async def _recommend(
    ctx: GymContext,
    member_id: uuid.UUID,
    payload: RecommendationIn,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
    *,
    for_staff: bool,
) -> RecommendationOut:
    _require_ai_use(ctx)
    await limiter.hit("workout-recommendation", str(ctx.user.id), settings.rate_limit("ai_request"))
    recommendation, plans = await service.recommend(
        db,
        ctx=ctx,
        settings=settings,
        meta=meta,
        member_id=member_id,
        request=_request(payload),
        days_per_week=getattr(payload, "days_per_week", None),
        for_staff=for_staff,
    )
    out = RecommendationOut.model_validate(recommendation)
    out.plan_suggestions = [PlanSuggestionOut.model_validate(p) for p in plans]
    return out


async def _alternatives(
    ctx: GymContext,
    member_id: uuid.UUID,
    payload: AlternativesIn,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> AlternativesOut:
    _require_ai_use(ctx)
    await limiter.hit("workout-recommendation", str(ctx.user.id), settings.rate_limit("ai_request"))
    target, found = await service.find_alternatives(
        db,
        ctx=ctx,
        settings=settings,
        meta=meta,
        member_id=member_id,
        exercise_id=payload.exercise_id,
        equipment=frozenset(payload.available_equipment)
        if payload.available_equipment is not None
        else None,
        level=payload.experience_level.value if payload.experience_level else None,
    )
    return AlternativesOut(
        exercise_id=target.id,
        exercise_name=target.name,
        alternatives=[AlternativeOut.model_validate(a) for a in found],
    )


# --- Members (self) -------------------------------------------------------------------------


@router.post(
    "/me/workout-recommendations",
    response_model=RecommendationOut,
    responses=ERRORS,
    summary="Recommend a workout for me (rule-based AI, explained)",
)
async def my_recommendation(
    payload: RecommendationIn,
    ctx: SelfWorkouts,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> RecommendationOut:
    member_id = service.own_member_id(ctx)
    return await _recommend(ctx, member_id, payload, db, settings, limiter, meta, for_staff=False)


@router.post(
    "/me/exercise-alternatives",
    response_model=AlternativesOut,
    responses=ERRORS,
    summary="Alternatives to an exercise with the equipment I have",
)
async def my_alternatives(
    payload: AlternativesIn,
    ctx: SelfWorkouts,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> AlternativesOut:
    member_id = service.own_member_id(ctx)
    return await _alternatives(ctx, member_id, payload, db, settings, limiter, meta)


@router.get(
    "/me/training-restrictions",
    response_model=RestrictionsOut,
    responses=error_responses(401, 403, 404),
    summary="My recorded training restrictions",
)
async def my_restrictions(ctx: SelfWorkouts, db: DbSession) -> RestrictionsOut:
    member_id = service.own_member_id(ctx)
    return _restrictions_out(await service.get_restrictions(db, ctx.gym.id, member_id))


# --- Staff ----------------------------------------------------------------------------------


@router.post(
    "/members/{member_id}/workout-recommendations",
    response_model=RecommendationOut,
    responses=ERRORS,
    summary="Recommend a workout and suggest gym plans for a member (trainers: own members)",
)
async def member_recommendation(
    member_id: uuid.UUID,
    payload: StaffRecommendationIn,
    ctx: WorkoutsReader,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> RecommendationOut:
    target = await service.staff_member_id(db, ctx, member_id)
    return await _recommend(ctx, target, payload, db, settings, limiter, meta, for_staff=True)


@router.post(
    "/members/{member_id}/exercise-alternatives",
    response_model=AlternativesOut,
    responses=ERRORS,
    summary="Alternatives to an exercise for a member (trainers: own members)",
)
async def member_alternatives(
    member_id: uuid.UUID,
    payload: AlternativesIn,
    ctx: WorkoutsReader,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
) -> AlternativesOut:
    target = await service.staff_member_id(db, ctx, member_id)
    return await _alternatives(ctx, target, payload, db, settings, limiter, meta)


@router.get(
    "/members/{member_id}/training-restrictions",
    response_model=RestrictionsOut,
    responses=error_responses(401, 403, 404),
    summary="A member's training restrictions (trainers: own members)",
)
async def member_restrictions(
    member_id: uuid.UUID, ctx: WorkoutsReader, db: DbSession
) -> RestrictionsOut:
    target = await service.staff_member_id(db, ctx, member_id)
    return _restrictions_out(await service.get_restrictions(db, ctx.gym.id, target))


@router.put(
    "/members/{member_id}/training-restrictions",
    response_model=RestrictionsOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Record a member's training restrictions (trainers: own members)",
)
async def set_member_restrictions(
    member_id: uuid.UUID,
    payload: RestrictionsIn,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> RestrictionsOut:
    target = await service.staff_member_id(db, ctx, member_id)
    row = await service.set_restrictions(
        db,
        ctx=ctx,
        meta=meta,
        member_id=target,
        avoid_categories=[c.value for c in payload.avoid_categories],
        avoid_exercise_types=[t.value for t in payload.avoid_exercise_types],
        avoid_exercise_ids=payload.avoid_exercise_ids,
        max_difficulty=payload.max_difficulty.value if payload.max_difficulty else None,
        note=payload.note or None,
    )
    return _restrictions_out(row)
