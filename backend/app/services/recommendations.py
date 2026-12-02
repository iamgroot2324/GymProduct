"""Workout recommendations (Milestone 6, Stage 4): data loading, access rules, audit.

Access (the gym and member always come from the authenticated context):
* Members: their own recommendations/alternatives/restrictions only - the member id is the
  one linked to their membership, never a client value.
* Staff: through `member_for_staff` (M5) - the member must be in the caller's gym, and
  trainers must be linked to the member. Owners/managers follow existing gym permissions.
* The requester needs AI consent and the gym must have AI enabled (Stage 1 rules).
* The member's workout history is used ONLY when the member consented to personal-data use
  (checked via app_ai_member_personal_consent, which returns a boolean and nothing else).
* Restrictions are always applied (they only remove exercises); their note is never used.
* Every recommendation request is audited as `ai.request` (no content). No LLM is called,
  so no AI usage quota is consumed.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import recommender as engine
from app.core.config import Settings
from app.core.context import RequestMeta
from app.core.errors import NotFoundError, PermissionDeniedError, UnprocessableError
from app.db.base import utcnow
from app.models import AuditAction, MemberTrainingRestriction
from app.models.training import (
    AssignmentStatus,
    Exercise,
    ExerciseLogStatus,
    PlanStatus,
    WorkoutAssignment,
    WorkoutExerciseLog,
    WorkoutLog,
    WorkoutLogStatus,
    WorkoutPlan,
    WorkoutPlanDay,
    WorkoutPlanItem,
    WorkoutPlanVersion,
    WorkoutSetLog,
)
from app.services.ai import AiNotAvailable, effective_settings, get_consent, require_consent
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext
from app.services.workout_tracking import member_for_staff

HISTORY_DAYS = 120


# --- Who is the member? ---------------------------------------------------------------------


def own_member_id(ctx: GymContext) -> uuid.UUID:
    member_id = ctx.membership.member_id
    if member_id is None:
        raise PermissionDeniedError(
            "Only members with a member record have personal recommendations.",
            code="member_record_required",
        )
    return member_id


async def staff_member_id(db: AsyncSession, ctx: GymContext, member_id: uuid.UUID) -> uuid.UUID:
    return (await member_for_staff(db, ctx, member_id)).id


async def require_ai(db: AsyncSession, ctx: GymContext, settings: Settings) -> None:
    require_consent(await get_consent(db, ctx))
    if not (await effective_settings(db, ctx.gym.id, settings)).enabled:
        raise AiNotAvailable("AI features are turned off for this gym.")


# --- Loading --------------------------------------------------------------------------------


def _info(e: Exercise) -> engine.ExerciseInfo:
    return engine.ExerciseInfo(
        id=e.id,
        name=e.name,
        category=e.category,
        exercise_type=e.exercise_type,
        difficulty=e.difficulty,
        equipment=tuple(e.equipment or ()),
        muscles=tuple(e.target_muscles or ()),
        default_sets=e.default_sets,
        default_rest=e.default_rest_seconds,
    )


async def load_exercises(db: AsyncSession, gym_id: uuid.UUID) -> list[engine.ExerciseInfo]:
    rows = await db.scalars(
        select(Exercise)
        .where(
            Exercise.is_active.is_(True),
            or_(Exercise.gym_id.is_(None), Exercise.gym_id == gym_id),
        )
        .order_by(Exercise.name, Exercise.id)
    )
    return [_info(e) for e in rows]


async def get_restrictions(
    db: AsyncSession, gym_id: uuid.UUID, member_id: uuid.UUID
) -> MemberTrainingRestriction | None:
    return await db.scalar(
        select(MemberTrainingRestriction).where(
            MemberTrainingRestriction.gym_id == gym_id,
            MemberTrainingRestriction.member_id == member_id,
        )
    )


def to_rules(row: MemberTrainingRestriction | None) -> engine.Restrictions:
    if row is None:
        return engine.Restrictions()
    return engine.Restrictions(
        avoid_categories=frozenset(row.avoid_categories or ()),
        avoid_types=frozenset(row.avoid_exercise_types or ()),
        avoid_exercise_ids=frozenset(uuid.UUID(str(i)) for i in row.avoid_exercise_ids or ()),
        max_difficulty=row.max_difficulty,
    )


async def personal_consent(db: AsyncSession, member_id: uuid.UUID) -> bool:
    return bool(
        await db.scalar(text("SELECT app_ai_member_personal_consent(:m)"), {"m": member_id})
    )


async def load_history(
    db: AsyncSession, gym_id: uuid.UUID, member_id: uuid.UUID, now: datetime
) -> engine.History:
    """The member's real records only (every query filters on this gym and member)."""
    mine = (WorkoutLog.gym_id == gym_id, WorkoutLog.member_id == member_id)
    done = WorkoutLog.status == WorkoutLogStatus.COMPLETED.value

    async def completed_since(days: int) -> int:
        since = now - timedelta(days=days)
        return int(
            await db.scalar(
                select(func.count()).where(*mine, done, WorkoutLog.completed_at >= since)
            )
            or 0
        )

    last_completed = await db.scalar(select(func.max(WorkoutLog.completed_at)).where(*mine, done))
    trained = (
        await db.execute(
            select(Exercise.category, func.max(WorkoutExerciseLog.completed_at))
            .join(WorkoutLog, WorkoutLog.id == WorkoutExerciseLog.workout_log_id)
            .join(Exercise, Exercise.id == WorkoutExerciseLog.exercise_id)
            .where(
                *mine,
                WorkoutExerciseLog.status == ExerciseLogStatus.COMPLETED.value,
                WorkoutExerciseLog.completed_at >= now - timedelta(days=14),
            )
            .group_by(Exercise.category)
        )
    ).all()
    sets = (
        await db.execute(
            select(
                WorkoutExerciseLog.exercise_id,
                WorkoutLog.workout_date,
                WorkoutSetLog.weight_kg,
                WorkoutSetLog.reps,
            )
            .join(WorkoutExerciseLog, WorkoutExerciseLog.id == WorkoutSetLog.exercise_log_id)
            .join(WorkoutLog, WorkoutLog.id == WorkoutExerciseLog.workout_log_id)
            .where(*mine, done, WorkoutLog.completed_at >= now - timedelta(days=HISTORY_DAYS))
        )
    ).all()
    per_session: dict[uuid.UUID, dict[Any, list[tuple[Decimal | None, int | None]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for exercise_id, day, weight, reps in sets:
        per_session[exercise_id][day].append((weight, reps))
    performance: dict[uuid.UUID, list[engine.SessionPerformance]] = {}
    for exercise_id, days in per_session.items():
        sessions = []
        for day in sorted(days):
            weighted = [(w, r) for w, r in days[day] if w is not None]
            if weighted:
                top = max(w for w, _ in weighted)
                reps_at_top = min(
                    (r for w, r in weighted if w == top and r is not None), default=None
                )
                sessions.append(engine.SessionPerformance(day, top, reps_at_top))
            else:
                reps_only = [r for _, r in days[day] if r is not None]
                sessions.append(
                    engine.SessionPerformance(day, None, min(reps_only) if reps_only else None)
                )
        performance[exercise_id] = sessions
    plan = (
        await db.execute(
            select(WorkoutPlanVersion.goal, WorkoutPlanVersion.difficulty)
            .join(WorkoutAssignment, WorkoutAssignment.plan_version_id == WorkoutPlanVersion.id)
            .where(
                WorkoutAssignment.gym_id == gym_id,
                WorkoutAssignment.member_id == member_id,
                WorkoutAssignment.status == AssignmentStatus.ACTIVE.value,
            )
            .order_by(WorkoutAssignment.created_at.desc())
            .limit(1)
        )
    ).first()
    return engine.History(
        completed_last_7=await completed_since(7),
        completed_last_28=await completed_since(28),
        last_completed=last_completed.date() if last_completed else None,
        last_trained={category: at for category, at in trained if at is not None},
        performance=performance,
        plan_goal=plan[0] if plan else None,
        plan_difficulty=plan[1] if plan else None,
    )


async def load_plans(
    db: AsyncSession, gym_id: uuid.UUID, exercises: list[engine.ExerciseInfo]
) -> list[engine.PlanInfo]:
    """Published gym plans (their current version), excluding member-specific versions."""
    by_id = {e.id: e for e in exercises}
    versions = (
        await db.execute(
            select(WorkoutPlan.id, WorkoutPlanVersion)
            .join(
                WorkoutPlanVersion,
                (WorkoutPlanVersion.plan_id == WorkoutPlan.id)
                & (WorkoutPlanVersion.version == WorkoutPlan.current_version),
            )
            .where(
                WorkoutPlan.gym_id == gym_id,
                WorkoutPlan.status == PlanStatus.PUBLISHED.value,
                WorkoutPlanVersion.custom_for_member_id.is_(None),
            )
        )
    ).all()
    if not versions:
        return []
    items = (
        await db.execute(
            select(WorkoutPlanDay.version_id, WorkoutPlanItem.exercise_id)
            .join(WorkoutPlanDay, WorkoutPlanDay.id == WorkoutPlanItem.day_id)
            .where(WorkoutPlanDay.version_id.in_([v.id for _, v in versions]))
        )
    ).all()
    per_version: dict[uuid.UUID, list[engine.ExerciseInfo]] = defaultdict(list)
    for version_id, exercise_id in items:
        if exercise_id in by_id:
            per_version[version_id].append(by_id[exercise_id])
    return [
        engine.PlanInfo(
            id=plan_id,
            name=v.name,
            goal=v.goal,
            difficulty=v.difficulty,
            days_per_week=v.days_per_week,
            duration_weeks=v.duration_weeks,
            exercises=tuple(per_version.get(v.id, [])),
        )
        for plan_id, v in versions
    ]


# --- Use cases ------------------------------------------------------------------------------


def _audit(
    db: AsyncSession,
    ctx: GymContext,
    meta: RequestMeta,
    member_id: uuid.UUID,
    kind: str,
    personal: bool,
) -> None:
    record_audit_event(
        db,
        action=AuditAction.AI_REQUEST,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="member",
        target_id=member_id,
        details={
            "feature": "workout_recommendation",
            "kind": kind,
            "engine": engine.ENGINE,
            "personal_data_used": personal,
        },
    )


async def recommend(
    db: AsyncSession,
    *,
    ctx: GymContext,
    settings: Settings,
    meta: RequestMeta,
    member_id: uuid.UUID,
    request: engine.Request,
    days_per_week: int | None = None,
    for_staff: bool,
) -> tuple[engine.Recommendation, list[engine.PlanSuggestion]]:
    await require_ai(db, ctx, settings)
    now = utcnow()
    exercises = await load_exercises(db, ctx.gym.id)
    rules = to_rules(await get_restrictions(db, ctx.gym.id, member_id))
    history = (
        await load_history(db, ctx.gym.id, member_id, now)
        if await personal_consent(db, member_id)
        else None
    )
    recommendation = engine.recommend_session(request, exercises, rules, history, now=now)
    plans: list[engine.PlanSuggestion] = []
    if for_staff and not request.current_pain:
        plans = engine.suggest_plans(
            await load_plans(db, ctx.gym.id, exercises),
            goal=recommendation.goal,
            level=recommendation.level,
            restrictions=rules,
            equipment=request.equipment,
            days_per_week=days_per_week,
        )
    _audit(db, ctx, meta, member_id, "session", recommendation.personalized)
    await db.commit()
    return recommendation, plans


async def find_alternatives(
    db: AsyncSession,
    *,
    ctx: GymContext,
    settings: Settings,
    meta: RequestMeta,
    member_id: uuid.UUID,
    exercise_id: uuid.UUID,
    equipment: frozenset[str] | None,
    level: str | None,
) -> tuple[engine.ExerciseInfo, list[engine.Alternative]]:
    await require_ai(db, ctx, settings)
    exercises = await load_exercises(db, ctx.gym.id)
    target = next((e for e in exercises if e.id == exercise_id), None)
    if target is None:
        raise NotFoundError("Exercise not found.", code="exercise_not_found")
    rules = to_rules(await get_restrictions(db, ctx.gym.id, member_id))
    found = engine.alternatives(
        target,
        exercises,
        equipment=equipment,
        restrictions=rules,
        level=level or rules.max_difficulty or "advanced",
    )
    _audit(db, ctx, meta, member_id, "alternatives", False)
    await db.commit()
    return target, found


async def set_restrictions(
    db: AsyncSession,
    *,
    ctx: GymContext,
    meta: RequestMeta,
    member_id: uuid.UUID,
    avoid_categories: list[str],
    avoid_exercise_types: list[str],
    avoid_exercise_ids: list[uuid.UUID],
    max_difficulty: str | None,
    note: str | None,
) -> MemberTrainingRestriction:
    known = {e.id for e in await load_exercises(db, ctx.gym.id)}
    unknown = [str(i) for i in avoid_exercise_ids if i not in known]
    if unknown:
        raise UnprocessableError(
            "Some restricted exercises do not exist in this gym's library.",
            code="exercise_not_found",
        )
    row = await get_restrictions(db, ctx.gym.id, member_id)
    if row is None:
        row = MemberTrainingRestriction(gym_id=ctx.gym.id, member_id=member_id)
        db.add(row)
    row.avoid_categories = sorted(set(avoid_categories))
    row.avoid_exercise_types = sorted(set(avoid_exercise_types))
    row.avoid_exercise_ids = sorted({str(i) for i in avoid_exercise_ids})
    row.max_difficulty = max_difficulty
    row.note = note
    row.updated_by_user_id = ctx.user.id
    record_audit_event(
        db,
        action=AuditAction.TRAINING_RESTRICTIONS_UPDATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="member",
        target_id=member_id,
        details={
            "avoid_categories": row.avoid_categories,
            "avoid_exercise_types": row.avoid_exercise_types,
            "avoid_exercise_count": len(row.avoid_exercise_ids),
            "max_difficulty": max_difficulty,
            "has_note": bool(note),
        },
    )
    await db.commit()
    await db.refresh(row)
    return row
