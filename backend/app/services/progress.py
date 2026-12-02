"""Progress predictions (Milestone 6, Stage 5): data loading, access, consent and audit.

* The member comes from the authenticated context: members get their own (member id from
  their membership); staff go through the M5 `member_for_staff` rule (trainers: linked
  members only; owners/managers: their gym). Reused from Stage 4.
* Predictions are inherently personal, so the MEMBER's explicit personal-data consent is
  required (Stage 4's app_ai_member_personal_consent check); without it nothing is loaded.
* Only the member's own completed workouts in this gym are read (gym + member filters on
  every query, plus RLS). Audit records the request and which metrics were produced - no
  dates, weights, reps or exercise names.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import forecast
from app.core.config import Settings
from app.core.context import RequestMeta
from app.core.errors import PermissionDeniedError
from app.models import AuditAction
from app.models.training import (
    AssignmentStatus,
    Exercise,
    WorkoutAssignment,
    WorkoutExerciseLog,
    WorkoutLog,
    WorkoutLogStatus,
    WorkoutPlanVersion,
    WorkoutSetLog,
)
from app.services.audit import record_audit_event
from app.services.recommendations import personal_consent, require_ai
from app.services.tenancy import GymContext

HISTORY_WEEKS = 26


async def load_member_data(
    db: AsyncSession, gym_id: uuid.UUID, member_id: uuid.UUID, today: date
) -> forecast.MemberData:
    since = today - timedelta(weeks=HISTORY_WEEKS)
    mine = (
        WorkoutLog.gym_id == gym_id,
        WorkoutLog.member_id == member_id,
        WorkoutLog.status == WorkoutLogStatus.COMPLETED.value,
        WorkoutLog.workout_date >= since,
    )
    dates = list(await db.scalars(select(WorkoutLog.workout_date).where(*mine)))
    rows = (
        await db.execute(
            select(
                WorkoutExerciseLog.exercise_id,
                Exercise.name,
                WorkoutLog.workout_date,
                WorkoutSetLog.weight_kg,
                WorkoutSetLog.reps,
            )
            .join(WorkoutExerciseLog, WorkoutExerciseLog.id == WorkoutSetLog.exercise_log_id)
            .join(WorkoutLog, WorkoutLog.id == WorkoutExerciseLog.workout_log_id)
            .join(Exercise, Exercise.id == WorkoutExerciseLog.exercise_id)
            .where(
                *mine,
                WorkoutSetLog.weight_kg.is_not(None),
                WorkoutSetLog.reps.is_not(None),
            )
        )
    ).all()
    plan = (
        await db.execute(
            select(WorkoutPlanVersion.goal, WorkoutPlanVersion.days_per_week)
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
    return forecast.MemberData(
        workout_dates=sorted(dates),
        sets=[
            forecast.LoggedSet(exercise_id, name, day, weight, reps)
            for exercise_id, name, day, weight, reps in rows
            if weight is not None and reps is not None
        ],
        plan_goal=plan[0] if plan else None,
        plan_days_per_week=plan[1] if plan else None,
    )


async def predict_progress(
    db: AsyncSession,
    *,
    ctx: GymContext,
    settings: Settings,
    meta: RequestMeta,
    member_id: uuid.UUID,
    horizon_weeks: int,
    today: date,
) -> forecast.Prediction:
    await require_ai(db, ctx, settings)
    if not await personal_consent(db, member_id):
        raise PermissionDeniedError(
            "Progress predictions use personal workout data. The member must allow AI use "
            "of their fitness data in their AI privacy settings first.",
            code="personal_data_consent_required",
        )
    data = await load_member_data(db, ctx.gym.id, member_id, today)
    prediction = forecast.predict(data, today=today, horizon_weeks=horizon_weeks)
    record_audit_event(
        db,
        action=AuditAction.AI_REQUEST,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="member",
        target_id=member_id,
        details={
            "feature": "progress_prediction",
            "engine": forecast.ENGINE,
            "horizon_weeks": horizon_weeks,
            "metrics": {
                "consistency": prediction.consistency is not None,
                "volume": prediction.volume is not None,
                "strength": len(prediction.strength),
            },
            "personal_data_used": True,
        },
    )
    await db.commit()
    return prediction
