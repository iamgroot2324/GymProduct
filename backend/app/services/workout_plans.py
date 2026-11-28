"""Workout plan builder (Milestone 5): drafts, publishing, immutable versions, history,
duplication and archiving.

Model
* `workout_plans.draft` is the editable working copy (JSON validated as `PlanContent`).
  Every change bumps `revision`; writers must send the revision they edited (optimistic
  concurrency) and the plan row is locked while it changes, so concurrent edits never
  silently overwrite each other.
* Publishing copies the draft into new rows of the append-only version/day/item tables (RLS
  allows only SELECT and INSERT there) and clears the draft. Published versions are therefore
  never modified; editing a published plan starts a new draft from its latest version.

Rules
* Exercises must be visible to the gym (shared system exercises or the gym's own); ids from
  other gyms are rejected like unknown ids. Archived exercises are refused for new selections
  but remain valid where the plan already used them (previous draft or latest version).
* Owners and managers edit every plan. Trainers edit only plans they own (their trainer
  profile) and need an active trainer profile to create plans; they can read and duplicate
  all of the gym's plans. Receptionists have no access (no workouts permissions).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.core.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.rbac import GymRole, Permission
from app.db.base import utcnow
from app.db.errors import violates_constraint
from app.models import (
    AuditAction,
    EmploymentStatus,
    Exercise,
    PlanStatus,
    TrainerProfile,
    User,
    WorkoutPlan,
    WorkoutPlanDay,
    WorkoutPlanItem,
    WorkoutPlanVersion,
)
from app.schemas.workout_plan import PlanContent, PlanDay, PlanItem
from app.services import notify
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext
from app.services.trainers import own_trainer_profile

SORTS: dict[str, Any] = {
    "name": WorkoutPlan.name.asc(),
    "-name": WorkoutPlan.name.desc(),
    "-updated_at": WorkoutPlan.updated_at.desc(),
    "-created_at": WorkoutPlan.created_at.desc(),
}


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# --- Access ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Actor:
    ctx: GymContext
    trainer: TrainerProfile | None  # the caller's own trainer profile, if any

    @property
    def is_trainer(self) -> bool:
        return self.ctx.role is GymRole.TRAINER

    def can_edit(self, plan: WorkoutPlan) -> bool:
        if Permission.WORKOUTS_MANAGE not in self.ctx.permissions:
            return False
        if not self.is_trainer:
            return True
        return (
            self.trainer is not None
            and self.trainer.employment_status == EmploymentStatus.ACTIVE.value
            and plan.owner_trainer_id == self.trainer.id
        )


async def actor_for(db: AsyncSession, ctx: GymContext) -> Actor:
    return Actor(ctx=ctx, trainer=await own_trainer_profile(db, ctx))


def _require_edit(actor: Actor, plan: WorkoutPlan) -> None:
    if not actor.can_edit(plan):
        raise PermissionDeniedError(
            "Trainers can only change workout plans they own."
            if actor.is_trainer
            else "Your role does not allow changing workout plans.",
            code="insufficient_permissions",
        )
    if plan.status == PlanStatus.ARCHIVED.value:
        raise ConflictError(
            "Archived plans cannot be changed. Restore it first.", code="plan_archived"
        )


async def get_plan(
    db: AsyncSession, *, ctx: GymContext, plan_id: uuid.UUID, for_update: bool = False
) -> WorkoutPlan:
    stmt = select(WorkoutPlan).where(WorkoutPlan.id == plan_id, WorkoutPlan.gym_id == ctx.gym.id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    plan = await db.scalar(stmt)
    if plan is None:
        raise NotFoundError("Workout plan not found.", code="workout_plan_not_found")
    return plan


def _check_revision(plan: WorkoutPlan, revision: int) -> None:
    if plan.revision != revision:
        raise ConflictError(
            "This plan was changed by someone else. Reload it and apply your changes again.",
            code="plan_revision_conflict",
            details=[{"field": "revision", "message": f"current revision is {plan.revision}"}],
        )


# --- Content helpers ------------------------------------------------------------------------


def _with_keys(content: PlanContent) -> PlanContent:
    for day in content.days:
        day.key = day.key or uuid.uuid4()
        for item in day.items:
            item.key = item.key or uuid.uuid4()
    return content


def _revalidate(data: dict[str, Any]) -> PlanContent:
    try:
        return PlanContent.model_validate(data)
    except ValidationError as exc:
        raise UnprocessableError(
            "The plan is not valid after this change.",
            code="invalid_plan",
            details=[
                {"field": ".".join(str(p) for p in e["loc"]) or None, "message": e["msg"]}
                for e in exc.errors()
            ],
        ) from exc


def load_draft(plan: WorkoutPlan) -> PlanContent | None:
    return None if plan.draft is None else PlanContent.model_validate(plan.draft)


def exercise_ids(content: PlanContent | None) -> set[uuid.UUID]:
    if content is None:
        return set()
    return {item.exercise_id for day in content.days for item in day.items}


async def published_exercise_ids(db: AsyncSession, plan: WorkoutPlan) -> set[uuid.UUID]:
    if plan.current_version == 0:
        return set()
    rows = await db.scalars(
        select(WorkoutPlanItem.exercise_id)
        .join(WorkoutPlanDay, WorkoutPlanDay.id == WorkoutPlanItem.day_id)
        .join(WorkoutPlanVersion, WorkoutPlanVersion.id == WorkoutPlanDay.version_id)
        .where(
            WorkoutPlanVersion.plan_id == plan.id,
            WorkoutPlanVersion.version == plan.current_version,
        )
    )
    return set(rows)


async def exercises_by_id(
    db: AsyncSession, ctx: GymContext, ids: set[uuid.UUID]
) -> dict[uuid.UUID, Exercise]:
    if not ids:
        return {}
    rows = await db.scalars(
        select(Exercise).where(
            Exercise.id.in_(ids), or_(Exercise.gym_id.is_(None), Exercise.gym_id == ctx.gym.id)
        )
    )
    return {e.id: e for e in rows}


async def check_exercises(
    db: AsyncSession, ctx: GymContext, content: PlanContent, allowed_archived: set[uuid.UUID]
) -> dict[uuid.UUID, Exercise]:
    """Every exercise must be visible to the gym; archived ones only where already used."""
    ids = exercise_ids(content)
    found = await exercises_by_id(db, ctx, ids)
    missing = ids - found.keys()
    if missing:
        raise UnprocessableError(
            "Some exercises do not exist in your library.",
            code="exercise_not_found",
            details=[{"field": "exercise_id", "message": str(i)} for i in sorted(missing, key=str)],
        )
    archived = {i for i, e in found.items() if not e.is_active} - allowed_archived
    if archived:
        raise UnprocessableError(
            "Archived exercises cannot be added to plans: "
            + ", ".join(sorted(found[i].name for i in archived)),
            code="exercise_archived",
        )
    return found


def publish_issues(content: PlanContent | None) -> list[str]:
    if content is None:
        return ["There is no draft to publish."]
    issues: list[str] = []
    training = [d for d in content.days if not d.is_rest_day]
    if not training:
        issues.append("Add at least one training day.")
    elif len(training) != content.days_per_week:
        issues.append(
            f"The plan has {len(training)} training day(s) but days_per_week is "
            f"{content.days_per_week}."
        )
    for index, day in enumerate(content.days, start=1):
        if not day.is_rest_day and not day.items:
            issues.append(
                f"Day {index} ({day.title}) has no exercises; add some or mark it as rest."
            )
    return issues


# --- Listing --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PlanQuery:
    q: str | None = None
    status: str | None = None
    goal: str | None = None
    difficulty: str | None = None
    owner_trainer_id: uuid.UUID | None = None
    include_archived: bool = False
    sort: str = "-updated_at"
    limit: int = 50
    offset: int = 0


async def list_plans(
    db: AsyncSession, *, ctx: GymContext, query: PlanQuery
) -> tuple[list[tuple[WorkoutPlan, TrainerProfile | None]], int]:
    conditions: list[Any] = [WorkoutPlan.gym_id == ctx.gym.id]
    if query.q:
        pattern = f"%{_escape_like(query.q.strip())}%"
        conditions.append(WorkoutPlan.name.ilike(pattern, escape="\\"))
    if query.status:
        conditions.append(WorkoutPlan.status == query.status)
    elif not query.include_archived:
        conditions.append(WorkoutPlan.status != PlanStatus.ARCHIVED.value)
    if query.goal:
        conditions.append(WorkoutPlan.goal == query.goal)
    if query.difficulty:
        conditions.append(WorkoutPlan.difficulty == query.difficulty)
    if query.owner_trainer_id:
        conditions.append(WorkoutPlan.owner_trainer_id == query.owner_trainer_id)
    total = await db.scalar(select(func.count()).select_from(WorkoutPlan).where(*conditions))
    rows = await db.execute(
        select(WorkoutPlan, TrainerProfile)
        .outerjoin(TrainerProfile, TrainerProfile.id == WorkoutPlan.owner_trainer_id)
        .where(*conditions)
        .order_by(SORTS[query.sort], WorkoutPlan.id)
        .limit(query.limit)
        .offset(query.offset)
    )
    return [(plan, trainer) for plan, trainer in rows], int(total or 0)


async def owner_of(db: AsyncSession, plan: WorkoutPlan) -> TrainerProfile | None:
    if plan.owner_trainer_id is None:
        return None
    return await db.get(TrainerProfile, plan.owner_trainer_id)


# --- Create / draft editing -----------------------------------------------------------------


async def create_plan(
    db: AsyncSession, *, ctx: GymContext, content: PlanContent, meta: RequestMeta
) -> WorkoutPlan:
    actor = await actor_for(db, ctx)
    owner_id: uuid.UUID | None = None
    if actor.is_trainer:
        if (
            actor.trainer is None
            or actor.trainer.employment_status != EmploymentStatus.ACTIVE.value
        ):
            raise PermissionDeniedError(
                "An active trainer profile is required to create workout plans.",
                code="trainer_profile_required",
            )
        owner_id = actor.trainer.id
    content = _with_keys(content)
    await check_exercises(db, ctx, content, allowed_archived=set())
    plan = WorkoutPlan(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        name=content.name,
        goal=content.goal.value,
        difficulty=content.difficulty.value,
        status=PlanStatus.DRAFT.value,
        current_version=0,
        draft=content.model_dump(mode="json"),
        revision=0,
        owner_trainer_id=owner_id,
        created_by_user_id=ctx.user.id,
    )
    db.add(plan)
    record_audit_event(
        db,
        action=AuditAction.WORKOUT_PLAN_CREATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="workout_plan",
        target_id=plan.id,
        details={"name": plan.name},
    )
    await db.commit()
    return plan


async def _store_draft(
    db: AsyncSession,
    ctx: GymContext,
    plan: WorkoutPlan,
    content: PlanContent,
    meta: RequestMeta,
    change: str,
) -> WorkoutPlan:
    content = _with_keys(content)
    allowed = exercise_ids(load_draft(plan)) | await published_exercise_ids(db, plan)
    await check_exercises(db, ctx, content, allowed_archived=allowed)
    plan.draft = content.model_dump(mode="json")
    plan.revision += 1
    if plan.status == PlanStatus.DRAFT.value:  # list columns follow the draft until published
        plan.name = content.name
        plan.goal = content.goal.value
        plan.difficulty = content.difficulty.value
    record_audit_event(
        db,
        action=AuditAction.WORKOUT_PLAN_UPDATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="workout_plan",
        target_id=plan.id,
        details={"change": change, "revision": plan.revision},
    )
    await db.commit()
    return plan


async def _locked_for_edit(
    db: AsyncSession, ctx: GymContext, plan_id: uuid.UUID, revision: int
) -> WorkoutPlan:
    actor = await actor_for(db, ctx)
    plan = await get_plan(db, ctx=ctx, plan_id=plan_id, for_update=True)
    _require_edit(actor, plan)
    _check_revision(plan, revision)
    return plan


async def save_draft(
    db: AsyncSession,
    *,
    ctx: GymContext,
    plan_id: uuid.UUID,
    revision: int,
    content: PlanContent,
    meta: RequestMeta,
) -> WorkoutPlan:
    plan = await _locked_for_edit(db, ctx, plan_id, revision)
    if plan.draft is None:
        raise ConflictError(
            "This plan has no draft. Start a new version to edit it.", code="no_draft"
        )
    return await _store_draft(db, ctx, plan, content, meta, "draft_saved")


async def mutate_draft(
    db: AsyncSession,
    *,
    ctx: GymContext,
    plan_id: uuid.UUID,
    revision: int,
    change: str,
    mutate: Callable[[PlanContent], None],
    meta: RequestMeta,
) -> WorkoutPlan:
    """Apply one granular change (add/remove/reorder/move) to the draft."""
    plan = await _locked_for_edit(db, ctx, plan_id, revision)
    content = load_draft(plan)
    if content is None:
        raise ConflictError(
            "This plan has no draft. Start a new version to edit it.", code="no_draft"
        )
    mutate(content)
    content = _revalidate(content.model_dump(mode="json"))
    return await _store_draft(db, ctx, plan, content, meta, change)


def find_day(content: PlanContent, day_key: uuid.UUID) -> tuple[int, PlanDay]:
    for index, day in enumerate(content.days):
        if day.key == day_key:
            return index, day
    raise NotFoundError("Workout day not found in the draft.", code="plan_day_not_found")


def find_item(content: PlanContent, item_key: uuid.UUID) -> tuple[PlanDay, int, PlanItem]:
    for day in content.days:
        for index, item in enumerate(day.items):
            if item.key == item_key:
                return day, index, item
    raise NotFoundError("Exercise entry not found in the draft.", code="plan_item_not_found")


def insert_at(items: list[Any], value: Any, position: int | None) -> None:
    items.insert(len(items) if position is None else min(position - 1, len(items)), value)


# --- Versions -------------------------------------------------------------------------------


async def start_new_version(
    db: AsyncSession, *, ctx: GymContext, plan_id: uuid.UUID, revision: int, meta: RequestMeta
) -> WorkoutPlan:
    """Edit a published plan: copy its latest version into a new draft."""
    plan = await _locked_for_edit(db, ctx, plan_id, revision)
    if plan.draft is not None:
        raise ConflictError("This plan already has a draft.", code="draft_exists")
    content = await version_content(db, plan=plan, version=plan.current_version)
    plan.draft = content.model_dump(mode="json")
    plan.revision += 1
    record_audit_event(
        db,
        action=AuditAction.WORKOUT_PLAN_UPDATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="workout_plan",
        target_id=plan.id,
        details={"change": "new_version_started", "from_version": plan.current_version},
    )
    await db.commit()
    return plan


async def discard_draft(
    db: AsyncSession, *, ctx: GymContext, plan_id: uuid.UUID, revision: int, meta: RequestMeta
) -> WorkoutPlan:
    plan = await _locked_for_edit(db, ctx, plan_id, revision)
    if plan.draft is None:
        raise ConflictError("This plan has no draft.", code="no_draft")
    if plan.current_version == 0:
        raise ConflictError(
            "A plan that was never published has only its draft; archive it instead.",
            code="draft_is_only_content",
        )
    plan.draft = None
    plan.revision += 1
    record_audit_event(
        db,
        action=AuditAction.WORKOUT_PLAN_DRAFT_DISCARDED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="workout_plan",
        target_id=plan.id,
    )
    await db.commit()
    return plan


async def publish(
    db: AsyncSession, *, ctx: GymContext, plan_id: uuid.UUID, revision: int, meta: RequestMeta
) -> WorkoutPlan:
    plan = await _locked_for_edit(db, ctx, plan_id, revision)
    content = load_draft(plan)
    issues = publish_issues(content)
    if content is None or issues:
        raise UnprocessableError(
            "The draft is not ready to publish.",
            code="plan_not_ready",
            details=[{"field": None, "message": issue} for issue in issues],
        )
    # Everything in the draft passed the archived-exercise rule when it was saved; an exercise
    # archived since then stays usable by this plan, so only visibility is re-checked here.
    exercises = await check_exercises(db, ctx, content, allowed_archived=exercise_ids(content))
    number = plan.current_version + 1
    version = WorkoutPlanVersion(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        plan_id=plan.id,
        version=number,
        name=content.name,
        description=content.description,
        goal=content.goal.value,
        difficulty=content.difficulty.value,
        duration_weeks=content.duration_weeks,
        days_per_week=content.days_per_week,
        trainer_notes=content.trainer_notes,
        created_by_user_id=ctx.user.id,
        created_at=utcnow(),
    )
    db.add(version)
    await db.flush()  # rows below reference the version (no ORM relationships to order them)
    day_rows: list[tuple[WorkoutPlanDay, PlanDay]] = []
    for day_number, day in enumerate(content.days, start=1):
        row = WorkoutPlanDay(
            id=uuid.uuid4(),
            gym_id=ctx.gym.id,
            version_id=version.id,
            day_number=day_number,
            title=day.title,
            notes=day.notes,
            is_rest_day=day.is_rest_day,
        )
        db.add(row)
        day_rows.append((row, day))
    await db.flush()
    for row, day in day_rows:
        for position, item in enumerate(day.items, start=1):
            db.add(
                WorkoutPlanItem(
                    id=uuid.uuid4(),
                    gym_id=ctx.gym.id,
                    day_id=row.id,
                    position=position,
                    exercise_id=item.exercise_id,
                    exercise_name=exercises[item.exercise_id].name,
                    sets=item.sets,
                    reps_min=item.reps_min,
                    reps_max=item.reps_max,
                    load_kg=item.load_kg,
                    rest_seconds=item.rest_seconds,
                    duration_seconds=item.duration_seconds,
                    notes=item.notes,
                )
            )
    now = utcnow()
    plan.current_version = number
    plan.status = PlanStatus.PUBLISHED.value
    plan.published_at = now
    plan.name = content.name
    plan.goal = content.goal.value
    plan.difficulty = content.difficulty.value
    plan.draft = None
    plan.revision += 1
    record_audit_event(
        db,
        action=AuditAction.WORKOUT_PLAN_PUBLISHED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="workout_plan",
        target_id=plan.id,
        details={"version": number},
    )
    if number > 1:
        await notify.publish(
            db, ctx.gym.id, await notify.plan_update_notes(db, plan.id, content.name, number)
        )
    try:
        await db.commit()
    except IntegrityError as exc:  # pragma: no cover - the row lock serialises publishes
        await db.rollback()
        if violates_constraint(exc, "uq_workout_plan_versions_plan_id_version"):
            raise ConflictError(
                "This version was just published by someone else.", code="plan_revision_conflict"
            ) from exc
        raise
    return plan


async def list_versions(
    db: AsyncSession, *, plan: WorkoutPlan
) -> list[tuple[WorkoutPlanVersion, User | None]]:
    rows = await db.execute(
        select(WorkoutPlanVersion, User)
        .outerjoin(User, User.id == WorkoutPlanVersion.created_by_user_id)
        .where(
            WorkoutPlanVersion.plan_id == plan.id,
            WorkoutPlanVersion.custom_for_member_id.is_(None),
        )
        .order_by(WorkoutPlanVersion.version.desc())
    )
    return [(v, u) for v, u in rows]


async def get_version(
    db: AsyncSession, *, plan: WorkoutPlan, version: int
) -> tuple[WorkoutPlanVersion, User | None]:
    row = (
        await db.execute(
            select(WorkoutPlanVersion, User)
            .outerjoin(User, User.id == WorkoutPlanVersion.created_by_user_id)
            .where(WorkoutPlanVersion.plan_id == plan.id, WorkoutPlanVersion.version == version)
        )
    ).first()
    if row is None:
        raise NotFoundError("Plan version not found.", code="plan_version_not_found")
    return row[0], row[1]


async def version_rows(
    db: AsyncSession, version: WorkoutPlanVersion
) -> list[tuple[WorkoutPlanDay, list[WorkoutPlanItem]]]:
    days = list(
        await db.scalars(
            select(WorkoutPlanDay)
            .where(WorkoutPlanDay.version_id == version.id)
            .order_by(WorkoutPlanDay.day_number)
        )
    )
    items = (
        list(
            await db.scalars(
                select(WorkoutPlanItem)
                .where(WorkoutPlanItem.day_id.in_([d.id for d in days]))
                .order_by(WorkoutPlanItem.position)
            )
        )
        if days
        else []
    )
    by_day: dict[uuid.UUID, list[WorkoutPlanItem]] = {d.id: [] for d in days}
    for item in items:
        by_day[item.day_id].append(item)
    return [(d, by_day[d.id]) for d in days]


async def version_content(db: AsyncSession, *, plan: WorkoutPlan, version: int) -> PlanContent:
    """A published version as editable content (fresh keys for a new draft)."""
    row, _ = await get_version(db, plan=plan, version=version)
    days = await version_rows(db, row)
    return PlanContent(
        name=row.name,
        description=row.description,
        goal=row.goal,  # type: ignore[arg-type]
        difficulty=row.difficulty,  # type: ignore[arg-type]
        duration_weeks=row.duration_weeks,
        days_per_week=row.days_per_week,
        trainer_notes=row.trainer_notes,
        days=[
            PlanDay(
                key=uuid.uuid4(),
                title=day.title,
                notes=day.notes,
                is_rest_day=day.is_rest_day,
                items=[
                    PlanItem(
                        key=uuid.uuid4(),
                        exercise_id=item.exercise_id,
                        sets=item.sets,
                        reps_min=item.reps_min,
                        reps_max=item.reps_max,
                        load_kg=item.load_kg,
                        rest_seconds=item.rest_seconds,
                        duration_seconds=item.duration_seconds,
                        notes=item.notes,
                    )
                    for item in items
                ],
            )
            for day, items in days
        ],
    )


# --- Duplicate / archive --------------------------------------------------------------------


async def duplicate(
    db: AsyncSession,
    *,
    ctx: GymContext,
    plan_id: uuid.UUID,
    name: str | None,
    meta: RequestMeta,
) -> WorkoutPlan:
    """Copy the latest published version (or the draft of an unpublished plan) into a new
    draft plan owned by the caller (trainers) or the gym (managers)."""
    source = await get_plan(db, ctx=ctx, plan_id=plan_id)
    if source.current_version > 0:
        content = await version_content(db, plan=source, version=source.current_version)
    else:
        draft = load_draft(source)
        if draft is None:  # pragma: no cover - the database requires a draft for draft plans
            raise ConflictError("This plan has no content to copy.", code="no_draft")
        content = draft
    data = content.model_dump(mode="json")
    for day in data["days"]:
        day["key"] = None
        for item in day["items"]:
            item["key"] = None
    data["name"] = name or f"Copy of {content.name}"[:120]
    copy = _revalidate(data)
    actor = await actor_for(db, ctx)
    owner_id: uuid.UUID | None = None
    if actor.is_trainer:
        if (
            actor.trainer is None
            or actor.trainer.employment_status != EmploymentStatus.ACTIVE.value
        ):
            raise PermissionDeniedError(
                "An active trainer profile is required to create workout plans.",
                code="trainer_profile_required",
            )
        owner_id = actor.trainer.id
    # Exercises already used by the source plan stay allowed even if archived since.
    await check_exercises(db, ctx, copy, allowed_archived=exercise_ids(copy))
    plan = WorkoutPlan(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        name=copy.name,
        goal=copy.goal.value,
        difficulty=copy.difficulty.value,
        status=PlanStatus.DRAFT.value,
        current_version=0,
        draft=_with_keys(copy).model_dump(mode="json"),
        revision=0,
        owner_trainer_id=owner_id,
        created_by_user_id=ctx.user.id,
    )
    db.add(plan)
    record_audit_event(
        db,
        action=AuditAction.WORKOUT_PLAN_DUPLICATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="workout_plan",
        target_id=plan.id,
        details={"source_plan_id": str(source.id), "source_version": source.current_version},
    )
    await db.commit()
    return plan


async def set_archived(
    db: AsyncSession,
    *,
    ctx: GymContext,
    plan_id: uuid.UUID,
    archived: bool,
    meta: RequestMeta,
) -> WorkoutPlan:
    actor = await actor_for(db, ctx)
    plan = await get_plan(db, ctx=ctx, plan_id=plan_id, for_update=True)
    if not actor.can_edit(plan):
        raise PermissionDeniedError(
            "Trainers can only change workout plans they own.", code="insufficient_permissions"
        )
    is_archived = plan.status == PlanStatus.ARCHIVED.value
    if is_archived == archived:
        raise ConflictError(
            "The plan is already archived." if archived else "The plan is not archived.",
            code="plan_status_unchanged",
        )
    previous = plan.status
    if archived:
        plan.status = PlanStatus.ARCHIVED.value
        plan.archived_at = utcnow()
    else:
        plan.status = (
            PlanStatus.PUBLISHED.value if plan.current_version > 0 else PlanStatus.DRAFT.value
        )
        plan.archived_at = None
    plan.revision += 1
    record_audit_event(
        db,
        action=AuditAction.WORKOUT_PLAN_STATUS_CHANGED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="workout_plan",
        target_id=plan.id,
        details={"from": previous, "to": plan.status},
    )
    await db.commit()
    return plan
