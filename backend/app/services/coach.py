"""AI Fitness Coach context (Milestone 6, Stage 3).

Builds what the model may see for one coach reply, inside the worker's RLS context (the
gym and user of the API request that queued it):

* The caller's membership is re-read from the database; a suspended/removed membership gets
  no reply. Its role decides which knowledge audiences may be retrieved (Stage 2 rules).
* Knowledge passages come from Stage 2 retrieval (current gym, approved, audience-checked).
  If retrieval is unavailable the coach answers generally and says the materials were not
  available - it never fails the chat because of it.
* Personal fitness facts are added ONLY when the user consented to personal-data use AND
  their membership is linked to a member record. Every query filters on that member id
  and the current gym; only aggregate, non-identifying facts are read (active plan
  name/goal/level, completed workouts and gym visits in the last 30 days). No names,
  contact details, notes, payments or staff data. The model has no tools or SQL access.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.coach import (
    PersonalFacts,
    SafetyLevel,
    SourcePassage,
    coach_system_prompt,
)
from app.ai.embeddings import build_embedder
from app.ai.vector_store import build_vector_store
from app.core.config import Settings
from app.db.base import utcnow
from app.models import AiConsent, AttendanceRecord, GymMembership, MembershipStatus
from app.models.training import (
    AssignmentStatus,
    WorkoutAssignment,
    WorkoutLog,
    WorkoutLogStatus,
    WorkoutPlanVersion,
)
from app.services.knowledge import KnowledgeUnavailable, allowed_audiences, retrieve

RECENT_DAYS = 30
COACH_PASSAGES = 4


@dataclass(frozen=True, slots=True)
class CoachContext:
    system: str
    passages: list[SourcePassage]
    personalized: bool
    knowledge_status: str  # found | none | unavailable


async def personal_facts(
    db: AsyncSession, *, gym_id: uuid.UUID, member_id: uuid.UUID
) -> PersonalFacts:
    since = utcnow() - timedelta(days=RECENT_DAYS)
    plans = (
        await db.execute(
            select(WorkoutPlanVersion.name, WorkoutPlanVersion.goal, WorkoutPlanVersion.difficulty)
            .join(WorkoutAssignment, WorkoutAssignment.plan_version_id == WorkoutPlanVersion.id)
            .where(
                WorkoutAssignment.gym_id == gym_id,
                WorkoutAssignment.member_id == member_id,
                WorkoutAssignment.status == AssignmentStatus.ACTIVE.value,
            )
            .order_by(WorkoutAssignment.created_at.desc())
            .limit(3)
        )
    ).all()
    completed, last_done = (
        await db.execute(
            select(func.count(), func.max(WorkoutLog.completed_at)).where(
                WorkoutLog.gym_id == gym_id,
                WorkoutLog.member_id == member_id,
                WorkoutLog.status == WorkoutLogStatus.COMPLETED.value,
                WorkoutLog.completed_at >= since,
            )
        )
    ).one()
    visits = await db.scalar(
        select(func.count()).where(
            AttendanceRecord.gym_id == gym_id,
            AttendanceRecord.member_id == member_id,
            AttendanceRecord.check_in_at >= since,
        )
    )
    lines = [
        f"Active workout plan: {name} (goal: {goal}, level: {difficulty})"
        for name, goal, difficulty in plans
    ] or ["Active workout plan: none assigned"]
    lines.append(f"Completed workouts logged in the last {RECENT_DAYS} days: {int(completed)}")
    if last_done is not None:
        lines.append(f"Most recent completed workout: {last_done.date().isoformat()}")
    lines.append(f"Gym check-ins in the last {RECENT_DAYS} days: {int(visits or 0)}")
    return PersonalFacts(lines)


async def build_coach_context(
    db: AsyncSession,
    *,
    settings: Settings,
    gym_id: uuid.UUID,
    user_id: uuid.UUID,
    consent: AiConsent,
    question: str,
    level: SafetyLevel,
    embedder: Any = None,
    store: Any = None,
) -> CoachContext | None:
    """None when the user no longer has an active membership in this gym."""
    membership = await db.scalar(
        select(GymMembership).where(
            GymMembership.gym_id == gym_id,
            GymMembership.user_id == user_id,
            GymMembership.status == MembershipStatus.ACTIVE.value,
        )
    )
    if membership is None:
        return None
    knowledge_status = "none"
    passages: list[SourcePassage] = []
    try:
        found = await retrieve(
            db,
            gym_id=gym_id,
            audiences=allowed_audiences(membership.role),
            embedder=embedder or build_embedder(settings),
            store=store or build_vector_store(settings),
            query=question[:1000],
            limit=COACH_PASSAGES,
        )
        passages = [
            SourcePassage(
                citation=p.citation,
                document_id=str(p.document_id),
                title=p.title,
                page=p.page,
                section=p.section,
                source=p.source,
                text=p.text,
            )
            for p in found
        ]
        knowledge_status = "found" if passages else "none"
    except KnowledgeUnavailable:
        knowledge_status = "unavailable"

    personal: PersonalFacts | None = None
    if consent.personal_data_enabled and membership.member_id is not None:
        personal = await personal_facts(db, gym_id=gym_id, member_id=membership.member_id)
    return CoachContext(
        system=coach_system_prompt(passages, personal, level=level),
        passages=passages,
        personalized=personal is not None,
        knowledge_status=knowledge_status,
    )
