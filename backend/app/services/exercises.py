"""Exercise library (Milestone 5): shared system exercises plus each gym's own exercises.

* System exercises (gym_id NULL) are seeded by migration 0005 and readable by every gym. They
  are managed only by migrations run as the schema owner: the API has no endpoint that
  changes them, and RLS rejects any UPDATE/INSERT/DELETE of them by the runtime role.
* Gym exercises belong to one gym (RLS + explicit gym filters). They are archived
  (is_active = false) instead of deleted, because workout plans keep referencing them.
* A gym exercise may not reuse the name of another exercise of that gym or of an active
  system exercise, so pickers never show two identical names.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import String, case, cast, func, or_, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.rbac import Permission
from app.db.errors import violates_constraint
from app.models import AuditAction, Exercise
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext

EDITABLE_FIELDS = (
    "name",
    "description",
    "category",
    "target_muscles",
    "equipment",
    "exercise_type",
    "difficulty",
    "instructions",
    "default_sets",
    "default_reps",
    "default_rest_seconds",
    "default_duration_seconds",
    "media_url",
)
LIST_FIELDS = ("target_muscles", "equipment", "instructions")
SORTS: dict[str, Any] = {
    "name": Exercise.name_key.asc(),
    "-name": Exercise.name_key.desc(),
    "category": Exercise.category.asc(),
    "difficulty": case(
        {"beginner": 1, "intermediate": 2, "advanced": 3}, value=Exercise.difficulty
    ).asc(),
    "-difficulty": case(
        {"beginner": 1, "intermediate": 2, "advanced": 3}, value=Exercise.difficulty
    ).desc(),
    "-created_at": Exercise.created_at.desc(),
}


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _visible(ctx: GymContext) -> Any:
    """System exercises + this gym's (RLS enforces the same in the database)."""
    return or_(Exercise.gym_id.is_(None), Exercise.gym_id == ctx.gym.id)


def can_edit(ctx: GymContext, exercise: Exercise) -> bool:
    return exercise.gym_id == ctx.gym.id and Permission.EXERCISES_MANAGE in ctx.permissions


@dataclass(frozen=True, slots=True)
class ExerciseQuery:
    q: str | None = None
    category: str | None = None
    equipment: str | None = None
    difficulty: str | None = None
    exercise_type: str | None = None
    source: str = "all"  # all | system | gym
    include_archived: bool = False
    sort: str = "name"
    limit: int = 50
    offset: int = 0


def _conditions(ctx: GymContext, query: ExerciseQuery, *, with_category: bool = True) -> list[Any]:
    conditions: list[Any] = [_visible(ctx)]
    if query.source == "system":
        conditions.append(Exercise.gym_id.is_(None))
    elif query.source == "gym":
        conditions.append(Exercise.gym_id == ctx.gym.id)
    if not query.include_archived:
        conditions.append(Exercise.is_active.is_(true()))
    if query.q:
        pattern = f"%{_escape_like(' '.join(query.q.split()).lower())}%"
        conditions.append(
            or_(
                Exercise.name_key.like(pattern, escape="\\"),
                func.lower(cast(Exercise.target_muscles, String)).like(pattern, escape="\\"),
            )
        )
    if with_category and query.category:
        conditions.append(Exercise.category == query.category)
    if query.equipment:
        conditions.append(Exercise.equipment.contains([" ".join(query.equipment.lower().split())]))
    if query.difficulty:
        conditions.append(Exercise.difficulty == query.difficulty)
    if query.exercise_type:
        conditions.append(Exercise.exercise_type == query.exercise_type)
    return conditions


async def list_exercises(
    db: AsyncSession, *, ctx: GymContext, query: ExerciseQuery
) -> tuple[list[Exercise], int]:
    conditions = _conditions(ctx, query)
    total = await db.scalar(select(func.count()).select_from(Exercise).where(*conditions))
    rows = await db.scalars(
        select(Exercise)
        .where(*conditions)
        .order_by(SORTS[query.sort], Exercise.id)
        .limit(query.limit)
        .offset(query.offset)
    )
    return list(rows), int(total or 0)


async def facets(db: AsyncSession, *, ctx: GymContext, query: ExerciseQuery) -> dict[str, Any]:
    """Category counts (ignoring the category filter, for navigation tabs) and the equipment
    values in use, so filter controls only offer options that exist."""
    conditions = _conditions(ctx, query, with_category=False)
    counts = await db.execute(
        select(Exercise.category, func.count()).where(*conditions).group_by(Exercise.category)
    )
    element = func.jsonb_array_elements_text(Exercise.equipment).table_valued("value")
    equipment = await db.scalars(
        select(element.c.value)
        .select_from(Exercise)
        .join(element, true())
        .where(
            *_conditions(
                ctx, ExerciseQuery(source=query.source, include_archived=query.include_archived)
            )
        )
        .distinct()
        .order_by(element.c.value)
    )
    return {
        "categories": [{"category": c, "count": int(n)} for c, n in counts],
        "equipment": list(equipment),
    }


async def get_exercise(
    db: AsyncSession, *, ctx: GymContext, exercise_id: uuid.UUID, for_update: bool = False
) -> Exercise:
    stmt = select(Exercise).where(Exercise.id == exercise_id, _visible(ctx))
    if for_update:
        stmt = stmt.with_for_update()
    exercise = await db.scalar(stmt)
    if exercise is None:
        raise NotFoundError("Exercise not found.", code="exercise_not_found")
    return exercise


async def _editable(db: AsyncSession, ctx: GymContext, exercise_id: uuid.UUID) -> Exercise:
    # Read first: SELECT ... FOR UPDATE also applies the UPDATE policy under RLS, which hides
    # system rows, so the lock is taken only once the row is known to belong to the gym.
    exercise = await get_exercise(db, ctx=ctx, exercise_id=exercise_id)
    if exercise.gym_id is not None:
        exercise = await get_exercise(db, ctx=ctx, exercise_id=exercise_id, for_update=True)
    if exercise.gym_id is None:
        raise PermissionDeniedError(
            "System exercises are shared by all gyms and cannot be changed. "
            "Create your own exercise instead.",
            code="system_exercise_read_only",
        )
    return exercise


def _name_conflict() -> ConflictError:
    return ConflictError(
        "An exercise with this name already exists in your library.",
        code="exercise_name_taken",
    )


async def _check_name(
    db: AsyncSession, ctx: GymContext, name_key: str, exclude_id: uuid.UUID | None = None
) -> None:
    conditions: list[Any] = [
        Exercise.name_key == name_key,
        or_(
            Exercise.gym_id == ctx.gym.id,
            (Exercise.gym_id.is_(None)) & (Exercise.is_active.is_(true())),
        ),
    ]
    if exclude_id is not None:
        conditions.append(Exercise.id != exclude_id)
    if await db.scalar(select(Exercise.id).where(*conditions).limit(1)) is not None:
        raise _name_conflict()


async def create_exercise(
    db: AsyncSession, *, ctx: GymContext, data: dict[str, Any], meta: RequestMeta
) -> Exercise:
    name_key = data["name"].lower()
    await _check_name(db, ctx, name_key)
    values = {field: data.get(field) for field in EDITABLE_FIELDS}
    for field in LIST_FIELDS:
        values[field] = values[field] or []
    exercise = Exercise(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        name_key=name_key,
        is_active=True,
        created_by_user_id=ctx.user.id,
        **values,
    )
    db.add(exercise)
    record_audit_event(
        db,
        action=AuditAction.EXERCISE_CREATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="exercise",
        target_id=exercise.id,
        details={"name": exercise.name},
    )
    await _commit(db)
    return exercise


async def update_exercise(
    db: AsyncSession,
    *,
    ctx: GymContext,
    exercise_id: uuid.UUID,
    changes: dict[str, Any],
    meta: RequestMeta,
) -> Exercise:
    exercise = await _editable(db, ctx, exercise_id)
    for required in ("name", "category", "exercise_type", "difficulty"):
        if required in changes and changes[required] is None:
            changes.pop(required)
    for field in LIST_FIELDS:
        if field in changes and changes[field] is None:
            changes[field] = []
    if "name" in changes and changes["name"].lower() != exercise.name_key:
        await _check_name(db, ctx, changes["name"].lower(), exclude_id=exercise.id)
    changed = [f for f in EDITABLE_FIELDS if f in changes and getattr(exercise, f) != changes[f]]
    for field in changed:
        setattr(exercise, field, changes[field])
    if "name" in changed:
        exercise.name_key = exercise.name.lower()
    if changed:
        record_audit_event(
            db,
            action=AuditAction.EXERCISE_UPDATED,
            meta=meta,
            actor_user_id=ctx.user.id,
            gym_id=ctx.gym.id,
            target_type="exercise",
            target_id=exercise.id,
            details={"fields": changed},
        )
        await _commit(db)
    return exercise


async def set_archived(
    db: AsyncSession,
    *,
    ctx: GymContext,
    exercise_id: uuid.UUID,
    archived: bool,
    meta: RequestMeta,
) -> Exercise:
    exercise = await _editable(db, ctx, exercise_id)
    if exercise.is_active == (not archived):
        raise ConflictError(
            "The exercise is already archived." if archived else "The exercise is not archived.",
            code="exercise_status_unchanged",
        )
    if not archived:
        await _check_name(db, ctx, exercise.name_key, exclude_id=exercise.id)
    exercise.is_active = not archived
    record_audit_event(
        db,
        action=AuditAction.EXERCISE_ARCHIVED if archived else AuditAction.EXERCISE_RESTORED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="exercise",
        target_id=exercise.id,
    )
    await _commit(db)
    return exercise


async def _commit(db: AsyncSession) -> None:
    try:
        await db.commit()
    except IntegrityError as exc:  # concurrent create/rename with the same name
        await db.rollback()
        if violates_constraint(exc, "uq_exercises_gym_id_name_key"):
            raise _name_conflict() from exc
        raise
