"""Exercise library (Milestone 5): shared system exercises (read-only) and the gym's own
exercises (create, edit, archive/restore). Tenant-scoped like every gym route: the caller's
membership is resolved for the gym in the URL and RLS limits rows to that gym (plus the
shared system exercises)."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status

from app.api.deps import DbSession, ExercisesManager, ExercisesReader, PaginationDep, RequestMetaDep
from app.models import Difficulty, Exercise, ExerciseCategory, ExerciseType
from app.schemas.common import Page, error_responses
from app.schemas.exercise import (
    ExerciseCreate,
    ExerciseFacets,
    ExerciseOut,
    ExerciseUpdate,
)
from app.services import exercises as service
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}/exercises", tags=["exercises"])

Sort = Literal["name", "-name", "category", "difficulty", "-difficulty", "-created_at"]
Source = Literal["all", "system", "gym"]


def exercise_out(exercise: Exercise, ctx: GymContext) -> ExerciseOut:
    return ExerciseOut(
        id=exercise.id,
        source="system" if exercise.gym_id is None else "gym",
        name=exercise.name,
        description=exercise.description,
        category=ExerciseCategory(exercise.category),
        target_muscles=list(exercise.target_muscles or []),
        equipment=list(exercise.equipment or []),
        exercise_type=ExerciseType(exercise.exercise_type),
        difficulty=Difficulty(exercise.difficulty),
        instructions=list(exercise.instructions or []),
        default_sets=exercise.default_sets,
        default_reps=exercise.default_reps,
        default_rest_seconds=exercise.default_rest_seconds,
        default_duration_seconds=exercise.default_duration_seconds,
        media_url=exercise.media_url,
        is_active=exercise.is_active,
        editable=service.can_edit(ctx, exercise),
        created_at=exercise.created_at,
        updated_at=exercise.updated_at,
    )


def _query(
    q: str | None,
    category: ExerciseCategory | None,
    equipment: str | None,
    difficulty: Difficulty | None,
    exercise_type: ExerciseType | None,
    source: Source,
    include_archived: bool,
    sort: Sort = "name",
    limit: int = 50,
    offset: int = 0,
) -> service.ExerciseQuery:
    return service.ExerciseQuery(
        q=q.strip() if q and q.strip() else None,
        category=category.value if category else None,
        equipment=equipment.strip() if equipment and equipment.strip() else None,
        difficulty=difficulty.value if difficulty else None,
        exercise_type=exercise_type.value if exercise_type else None,
        source=source,
        include_archived=include_archived,
        sort=sort,
        limit=limit,
        offset=offset,
    )


SearchQ = Annotated[str | None, Query(max_length=100, description="Name or target muscle.")]
EquipmentQ = Annotated[str | None, Query(max_length=60, description="Exact equipment value.")]


@router.get(
    "",
    response_model=Page[ExerciseOut],
    responses=error_responses(401, 403, 404, 422),
    summary="List exercises (system + this gym's; search, filter, sort, paginate)",
)
async def list_exercises(
    ctx: ExercisesReader,
    db: DbSession,
    page: PaginationDep,
    q: SearchQ = None,
    category: ExerciseCategory | None = None,
    equipment: EquipmentQ = None,
    difficulty: Difficulty | None = None,
    exercise_type: ExerciseType | None = None,
    source: Source = "all",
    include_archived: bool = False,
    sort: Sort = "name",
) -> Page[ExerciseOut]:
    query = _query(
        q,
        category,
        equipment,
        difficulty,
        exercise_type,
        source,
        include_archived,
        sort,
        page.limit,
        page.offset,
    )
    rows, total = await service.list_exercises(db, ctx=ctx, query=query)
    return Page[ExerciseOut](
        items=[exercise_out(e, ctx) for e in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get(
    "/facets",
    response_model=ExerciseFacets,
    responses=error_responses(401, 403, 404),
    summary="Category counts and equipment values for filter controls",
)
async def exercise_facets(
    ctx: ExercisesReader,
    db: DbSession,
    q: SearchQ = None,
    equipment: EquipmentQ = None,
    difficulty: Difficulty | None = None,
    exercise_type: ExerciseType | None = None,
    source: Source = "all",
    include_archived: bool = False,
) -> ExerciseFacets:
    query = _query(q, None, equipment, difficulty, exercise_type, source, include_archived)
    return ExerciseFacets.model_validate(await service.facets(db, ctx=ctx, query=query))


@router.get(
    "/{exercise_id}",
    response_model=ExerciseOut,
    responses=error_responses(401, 403, 404),
    summary="Exercise details",
)
async def get_exercise(exercise_id: uuid.UUID, ctx: ExercisesReader, db: DbSession) -> ExerciseOut:
    return exercise_out(await service.get_exercise(db, ctx=ctx, exercise_id=exercise_id), ctx)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ExerciseOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Add an exercise to this gym's library",
)
async def create_exercise(
    payload: ExerciseCreate, ctx: ExercisesManager, db: DbSession, meta: RequestMetaDep
) -> ExerciseOut:
    exercise = await service.create_exercise(
        db, ctx=ctx, data=payload.model_dump(mode="json"), meta=meta
    )
    return exercise_out(exercise, ctx)


@router.patch(
    "/{exercise_id}",
    response_model=ExerciseOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Edit one of this gym's exercises (system exercises are read-only)",
)
async def update_exercise(
    exercise_id: uuid.UUID,
    payload: ExerciseUpdate,
    ctx: ExercisesManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> ExerciseOut:
    exercise = await service.update_exercise(
        db,
        ctx=ctx,
        exercise_id=exercise_id,
        changes=payload.model_dump(mode="json", exclude_unset=True),
        meta=meta,
    )
    return exercise_out(exercise, ctx)


@router.post(
    "/{exercise_id}/archive",
    response_model=ExerciseOut,
    responses=error_responses(401, 403, 404, 409),
    summary="Archive a gym exercise (hidden from the library; existing plans keep it)",
)
async def archive_exercise(
    exercise_id: uuid.UUID, ctx: ExercisesManager, db: DbSession, meta: RequestMetaDep
) -> ExerciseOut:
    exercise = await service.set_archived(
        db, ctx=ctx, exercise_id=exercise_id, archived=True, meta=meta
    )
    return exercise_out(exercise, ctx)


@router.post(
    "/{exercise_id}/restore",
    response_model=ExerciseOut,
    responses=error_responses(401, 403, 404, 409),
    summary="Restore an archived gym exercise",
)
async def restore_exercise(
    exercise_id: uuid.UUID, ctx: ExercisesManager, db: DbSession, meta: RequestMetaDep
) -> ExerciseOut:
    exercise = await service.set_archived(
        db, ctx=ctx, exercise_id=exercise_id, archived=False, meta=meta
    )
    return exercise_out(exercise, ctx)
