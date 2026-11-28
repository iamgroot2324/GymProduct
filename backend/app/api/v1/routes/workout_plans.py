"""Workout plan builder (Milestone 5): plan library, drafts (whole or granular edits),
publishing immutable versions, history, duplication and archiving.

Every draft change carries the `revision` the client edited; a stale revision returns 409
`plan_revision_conflict` instead of overwriting someone else's work.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession, PaginationDep, RequestMetaDep, WorkoutsManager, WorkoutsReader
from app.core.context import RequestMeta
from app.core.errors import UnprocessableError
from app.models import (
    Difficulty,
    Exercise,
    ExerciseCategory,
    PlanStatus,
    TrainerProfile,
    User,
    WorkoutGoal,
    WorkoutPlan,
    WorkoutPlanVersion,
)
from app.schemas.common import Page, error_responses
from app.schemas.workout_plan import (
    REHABILITATION_DISCLAIMER,
    DayAdd,
    DayOrder,
    DraftSave,
    DuplicateRequest,
    ExerciseRef,
    ItemAdd,
    ItemMove,
    ItemUpdate,
    PlanContent,
    PlanContentOut,
    PlanCreate,
    PlanDayOut,
    PlanDetailOut,
    PlanItemOut,
    PlanOut,
    PlanVersionOut,
    PlanVersionSummary,
    RevisionOnly,
    TrainerRef,
)
from app.services import workout_plans as service
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}/workout-plans", tags=["workout plans"])

Sort = Literal["name", "-name", "-updated_at", "-created_at"]
PLAN_ERRORS = error_responses(401, 403, 404, 409, 422)


def _disclaimer(goal: str) -> str | None:
    return REHABILITATION_DISCLAIMER if goal == WorkoutGoal.REHABILITATION_SUPPORT.value else None


def _ref(exercise_id: uuid.UUID, name: str, exercise: Exercise | None) -> ExerciseRef:
    if exercise is None:
        return ExerciseRef(id=exercise_id, name=name)
    return ExerciseRef(
        id=exercise.id,
        name=name,
        category=ExerciseCategory(exercise.category),
        source="system" if exercise.gym_id is None else "gym",
        is_active=exercise.is_active,
    )


def draft_out(content: PlanContent, exercises: dict[uuid.UUID, Exercise]) -> PlanContentOut:
    return PlanContentOut(
        name=content.name,
        description=content.description,
        goal=content.goal,
        difficulty=content.difficulty,
        duration_weeks=content.duration_weeks,
        days_per_week=content.days_per_week,
        trainer_notes=content.trainer_notes,
        disclaimer=_disclaimer(content.goal.value),
        days=[
            PlanDayOut(
                key=day.key or uuid.uuid4(),
                day_number=number,
                title=day.title,
                notes=day.notes,
                is_rest_day=day.is_rest_day,
                items=[
                    PlanItemOut(
                        key=item.key or uuid.uuid4(),
                        position=position,
                        exercise=_ref(
                            item.exercise_id,
                            exercises[item.exercise_id].name
                            if item.exercise_id in exercises
                            else "Unavailable exercise",
                            exercises.get(item.exercise_id),
                        ),
                        sets=item.sets,
                        reps_min=item.reps_min,
                        reps_max=item.reps_max,
                        load_kg=item.load_kg,
                        rest_seconds=item.rest_seconds,
                        duration_seconds=item.duration_seconds,
                        notes=item.notes,
                    )
                    for position, item in enumerate(day.items, start=1)
                ],
            )
            for number, day in enumerate(content.days, start=1)
        ],
    )


async def version_out(
    db: AsyncSession, ctx: GymContext, version: WorkoutPlanVersion, author: User | None
) -> PlanVersionOut:
    """A published version exactly as published (exercise names are snapshots)."""
    days = await service.version_rows(db, version)
    exercises = await service.exercises_by_id(
        db, ctx, {item.exercise_id for _, items in days for item in items}
    )
    return PlanVersionOut(
        version=version.version,
        name=version.name,
        goal=WorkoutGoal(version.goal),
        difficulty=Difficulty(version.difficulty),
        created_at=version.created_at,
        created_by_name=author.full_name if author else None,
        content=PlanContentOut(
            name=version.name,
            description=version.description,
            goal=WorkoutGoal(version.goal),
            difficulty=Difficulty(version.difficulty),
            duration_weeks=version.duration_weeks,
            days_per_week=version.days_per_week,
            trainer_notes=version.trainer_notes,
            disclaimer=_disclaimer(version.goal),
            days=[
                PlanDayOut(
                    key=day.id,
                    day_number=day.day_number,
                    title=day.title,
                    notes=day.notes,
                    is_rest_day=day.is_rest_day,
                    items=[
                        PlanItemOut(
                            key=item.id,
                            position=item.position,
                            exercise=_ref(
                                item.exercise_id,
                                item.exercise_name,
                                exercises.get(item.exercise_id),
                            ),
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
        ),
    )


def plan_out(plan: WorkoutPlan, owner: TrainerProfile | None, actor: service.Actor) -> PlanOut:
    return PlanOut(
        id=plan.id,
        name=plan.name,
        goal=WorkoutGoal(plan.goal),
        difficulty=Difficulty(plan.difficulty),
        status=PlanStatus(plan.status),
        current_version=plan.current_version,
        has_draft=plan.draft is not None,
        revision=plan.revision,
        owner_trainer=TrainerRef(id=owner.id, full_name=owner.full_name) if owner else None,
        can_edit=actor.can_edit(plan),
        published_at=plan.published_at,
        archived_at=plan.archived_at,
        created_at=plan.created_at,
        updated_at=plan.updated_at,
    )


async def detail_out(db: AsyncSession, ctx: GymContext, plan: WorkoutPlan) -> PlanDetailOut:
    actor = await service.actor_for(db, ctx)
    base = plan_out(plan, await service.owner_of(db, plan), actor)
    draft = service.load_draft(plan)
    published = None
    if plan.current_version > 0:
        version, author = await service.get_version(db, plan=plan, version=plan.current_version)
        published = await version_out(db, ctx, version, author)
    exercises = await service.exercises_by_id(db, ctx, service.exercise_ids(draft))
    return PlanDetailOut(
        **base.model_dump(),
        draft=draft_out(draft, exercises) if draft else None,
        published=published,
        publish_issues=service.publish_issues(draft) if draft else [],
    )


# --- Library --------------------------------------------------------------------------------


@router.get(
    "",
    response_model=Page[PlanOut],
    responses=error_responses(401, 403, 404, 422),
    summary="List workout plans (search, filter, sort, paginate)",
)
async def list_plans(
    ctx: WorkoutsReader,
    db: DbSession,
    page: PaginationDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    status_filter: Annotated[PlanStatus | None, Query(alias="status")] = None,
    goal: WorkoutGoal | None = None,
    difficulty: Difficulty | None = None,
    owner_trainer_id: uuid.UUID | None = None,
    include_archived: bool = False,
    sort: Sort = "-updated_at",
) -> Page[PlanOut]:
    actor = await service.actor_for(db, ctx)
    rows, total = await service.list_plans(
        db,
        ctx=ctx,
        query=service.PlanQuery(
            q=q,
            status=status_filter.value if status_filter else None,
            goal=goal.value if goal else None,
            difficulty=difficulty.value if difficulty else None,
            owner_trainer_id=owner_trainer_id,
            include_archived=include_archived,
            sort=sort,
            limit=page.limit,
            offset=page.offset,
        ),
    )
    return Page[PlanOut](
        items=[plan_out(p, t, actor) for p, t in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Create a workout plan (starts as a draft)",
)
async def create_plan(
    payload: PlanCreate, ctx: WorkoutsManager, db: DbSession, meta: RequestMetaDep
) -> PlanDetailOut:
    plan = await service.create_plan(
        db, ctx=ctx, content=PlanContent.model_validate(payload.model_dump()), meta=meta
    )
    return await detail_out(db, ctx, plan)


@router.get(
    "/{plan_id}",
    response_model=PlanDetailOut,
    responses=error_responses(401, 403, 404),
    summary="Plan details: draft (if any) and the latest published version",
)
async def get_plan(plan_id: uuid.UUID, ctx: WorkoutsReader, db: DbSession) -> PlanDetailOut:
    return await detail_out(db, ctx, await service.get_plan(db, ctx=ctx, plan_id=plan_id))


# --- Draft editing --------------------------------------------------------------------------


@router.put(
    "/{plan_id}/draft",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Replace the draft (details, days and exercises) - used by the builder",
)
async def save_draft(
    plan_id: uuid.UUID,
    payload: DraftSave,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> PlanDetailOut:
    plan = await service.save_draft(
        db, ctx=ctx, plan_id=plan_id, revision=payload.revision, content=payload.content, meta=meta
    )
    return await detail_out(db, ctx, plan)


async def _mutate(
    db: AsyncSession,
    ctx: GymContext,
    plan_id: uuid.UUID,
    revision: int,
    change: str,
    mutate: Callable[[PlanContent], None],
    meta: RequestMeta,
) -> PlanDetailOut:
    plan = await service.mutate_draft(
        db, ctx=ctx, plan_id=plan_id, revision=revision, change=change, mutate=mutate, meta=meta
    )
    return await detail_out(db, ctx, plan)


@router.post(
    "/{plan_id}/draft/days",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Add a workout or rest day to the draft",
)
async def add_day(
    plan_id: uuid.UUID, payload: DayAdd, ctx: WorkoutsManager, db: DbSession, meta: RequestMetaDep
) -> PlanDetailOut:
    def mutate(content: PlanContent) -> None:
        payload.day.key = None
        service.insert_at(content.days, payload.day, payload.position)

    return await _mutate(db, ctx, plan_id, payload.revision, "day_added", mutate, meta)


@router.delete(
    "/{plan_id}/draft/days/{day_key}",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Remove a day (and its exercises) from the draft",
)
async def remove_day(
    plan_id: uuid.UUID,
    day_key: uuid.UUID,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
    revision: Annotated[int, Query(ge=0)],
) -> PlanDetailOut:
    def mutate(content: PlanContent) -> None:
        index, _ = service.find_day(content, day_key)
        content.days.pop(index)

    return await _mutate(db, ctx, plan_id, revision, "day_removed", mutate, meta)


@router.put(
    "/{plan_id}/draft/days/order",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Reorder the draft's days (send every day key once)",
)
async def reorder_days(
    plan_id: uuid.UUID, payload: DayOrder, ctx: WorkoutsManager, db: DbSession, meta: RequestMetaDep
) -> PlanDetailOut:
    def mutate(content: PlanContent) -> None:
        current = {day.key: day for day in content.days}
        if set(payload.day_keys) != set(current) or len(payload.day_keys) != len(current):
            raise UnprocessableError(
                "Send every day key of the draft exactly once.", code="invalid_day_order"
            )
        content.days = [current[key] for key in payload.day_keys]

    return await _mutate(db, ctx, plan_id, payload.revision, "days_reordered", mutate, meta)


@router.post(
    "/{plan_id}/draft/days/{day_key}/exercises",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Add an exercise to a draft day",
)
async def add_item(
    plan_id: uuid.UUID,
    day_key: uuid.UUID,
    payload: ItemAdd,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> PlanDetailOut:
    def mutate(content: PlanContent) -> None:
        _, day = service.find_day(content, day_key)
        payload.item.key = None
        service.insert_at(day.items, payload.item, payload.position)

    return await _mutate(db, ctx, plan_id, payload.revision, "exercise_added", mutate, meta)


@router.patch(
    "/{plan_id}/draft/exercises/{item_key}",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Change an exercise entry (sets, reps, load, rest, duration, notes)",
)
async def update_item(
    plan_id: uuid.UUID,
    item_key: uuid.UUID,
    payload: ItemUpdate,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> PlanDetailOut:
    def mutate(content: PlanContent) -> None:
        day, index, _ = service.find_item(content, item_key)
        payload.item.key = item_key
        day.items[index] = payload.item

    return await _mutate(db, ctx, plan_id, payload.revision, "exercise_updated", mutate, meta)


@router.delete(
    "/{plan_id}/draft/exercises/{item_key}",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Remove an exercise entry from the draft",
)
async def remove_item(
    plan_id: uuid.UUID,
    item_key: uuid.UUID,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
    revision: Annotated[int, Query(ge=0)],
) -> PlanDetailOut:
    def mutate(content: PlanContent) -> None:
        day, index, _ = service.find_item(content, item_key)
        day.items.pop(index)

    return await _mutate(db, ctx, plan_id, revision, "exercise_removed", mutate, meta)


@router.post(
    "/{plan_id}/draft/exercises/{item_key}/move",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Move/reorder an exercise entry (within a day or to another day)",
)
async def move_item(
    plan_id: uuid.UUID,
    item_key: uuid.UUID,
    payload: ItemMove,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> PlanDetailOut:
    def mutate(content: PlanContent) -> None:
        day, index, item = service.find_item(content, item_key)
        _, target = service.find_day(content, payload.to_day_key)
        if target.is_rest_day:
            raise UnprocessableError(
                "Exercises cannot be moved to a rest day.", code="rest_day_has_no_exercises"
            )
        day.items.pop(index)
        service.insert_at(target.items, item, payload.position)

    return await _mutate(db, ctx, plan_id, payload.revision, "exercise_moved", mutate, meta)


# --- Lifecycle ------------------------------------------------------------------------------


@router.post(
    "/{plan_id}/publish",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Publish the draft as a new immutable version",
)
async def publish(
    plan_id: uuid.UUID,
    payload: RevisionOnly,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> PlanDetailOut:
    plan = await service.publish(db, ctx=ctx, plan_id=plan_id, revision=payload.revision, meta=meta)
    return await detail_out(db, ctx, plan)


@router.post(
    "/{plan_id}/new-version",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Start editing a published plan (copies its latest version into a new draft)",
)
async def new_version(
    plan_id: uuid.UUID,
    payload: RevisionOnly,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> PlanDetailOut:
    plan = await service.start_new_version(
        db, ctx=ctx, plan_id=plan_id, revision=payload.revision, meta=meta
    )
    return await detail_out(db, ctx, plan)


@router.delete(
    "/{plan_id}/draft",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Discard the unpublished changes of a published plan",
)
async def discard_draft(
    plan_id: uuid.UUID,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
    revision: Annotated[int, Query(ge=0)],
) -> PlanDetailOut:
    plan = await service.discard_draft(db, ctx=ctx, plan_id=plan_id, revision=revision, meta=meta)
    return await detail_out(db, ctx, plan)


@router.get(
    "/{plan_id}/versions",
    response_model=list[PlanVersionSummary],
    responses=error_responses(401, 403, 404),
    summary="Version history (newest first)",
)
async def list_versions(
    plan_id: uuid.UUID, ctx: WorkoutsReader, db: DbSession
) -> list[PlanVersionSummary]:
    plan = await service.get_plan(db, ctx=ctx, plan_id=plan_id)
    return [
        PlanVersionSummary(
            version=v.version,
            name=v.name,
            goal=WorkoutGoal(v.goal),
            difficulty=Difficulty(v.difficulty),
            created_at=v.created_at,
            created_by_name=u.full_name if u else None,
        )
        for v, u in await service.list_versions(db, plan=plan)
    ]


@router.get(
    "/{plan_id}/versions/{version}",
    response_model=PlanVersionOut,
    responses=error_responses(401, 403, 404),
    summary="One published version, exactly as published",
)
async def get_version(
    plan_id: uuid.UUID,
    version: Annotated[int, Path(ge=1, le=100_000)],
    ctx: WorkoutsReader,
    db: DbSession,
) -> PlanVersionOut:
    plan = await service.get_plan(db, ctx=ctx, plan_id=plan_id)
    row, author = await service.get_version(db, plan=plan, version=version)
    return await version_out(db, ctx, row, author)


@router.post(
    "/{plan_id}/duplicate",
    status_code=status.HTTP_201_CREATED,
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Copy a plan into a new draft",
)
async def duplicate(
    plan_id: uuid.UUID,
    payload: DuplicateRequest,
    ctx: WorkoutsManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> PlanDetailOut:
    plan = await service.duplicate(db, ctx=ctx, plan_id=plan_id, name=payload.name, meta=meta)
    return await detail_out(db, ctx, plan)


@router.post(
    "/{plan_id}/archive",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Archive a plan (hidden from the library; history is kept)",
)
async def archive(
    plan_id: uuid.UUID, ctx: WorkoutsManager, db: DbSession, meta: RequestMetaDep
) -> PlanDetailOut:
    plan = await service.set_archived(db, ctx=ctx, plan_id=plan_id, archived=True, meta=meta)
    return await detail_out(db, ctx, plan)


@router.post(
    "/{plan_id}/restore",
    response_model=PlanDetailOut,
    responses=PLAN_ERRORS,
    summary="Restore an archived plan",
)
async def restore(
    plan_id: uuid.UUID, ctx: WorkoutsManager, db: DbSession, meta: RequestMetaDep
) -> PlanDetailOut:
    plan = await service.set_archived(db, ctx=ctx, plan_id=plan_id, archived=False, meta=meta)
    return await detail_out(db, ctx, plan)
