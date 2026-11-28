"""Workout plan builder schemas (Milestone 5, stage 4).

`PlanContent` is both the editable draft (stored as JSON on workout_plans.draft) and the shape
of a published version. Days are ordered: their position is the day number (Day 1..7).
Days and exercises carry stable `key`s so single entries can be edited, moved or removed.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator

from app.models import Difficulty, ExerciseCategory, PlanStatus, WorkoutGoal
from app.schemas.common import RequestSchema, ResponseSchema

REHABILITATION_DISCLAIMER = (
    "Rehabilitation-oriented exercise programming only. This is not medical treatment and does "
    "not diagnose or treat injuries or medical conditions. Members should follow the advice of "
    "a qualified health professional."
)

PlanName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
DayTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
DayNotes = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
ItemNotes = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Load = Annotated[Decimal, Field(ge=0, le=1000, max_digits=6, decimal_places=2)]


class PlanItem(RequestSchema):
    """One exercise prescription. Needs repetitions, a duration (timed exercise) or both."""

    key: uuid.UUID | None = Field(default=None, description="Assigned by the server if omitted.")
    exercise_id: uuid.UUID
    sets: int = Field(ge=1, le=20)
    reps_min: int | None = Field(default=None, ge=1, le=500)
    reps_max: int | None = Field(default=None, ge=1, le=500)
    load_kg: Load | None = None
    rest_seconds: int = Field(default=60, ge=0, le=900)
    duration_seconds: int | None = Field(default=None, ge=1, le=14400)
    notes: ItemNotes | None = Field(default=None, description="Trainer instructions.")

    @field_validator("load_kg")
    @classmethod
    def _two_places(cls, value: Decimal | None) -> Decimal | None:
        # Same representation as the NUMERIC(7,2) column of published versions.
        return None if value is None else value.quantize(Decimal("0.01"))

    @model_validator(mode="after")
    def _combination(self) -> PlanItem:
        if self.reps_min is None and self.duration_seconds is None:
            raise ValueError("Set repetitions (reps_min) or a duration for each exercise.")
        if self.reps_max is not None:
            if self.reps_min is None:
                raise ValueError("reps_max needs reps_min.")
            if self.reps_max < self.reps_min:
                raise ValueError("reps_max must be at least reps_min.")
        return self


class PlanDay(RequestSchema):
    key: uuid.UUID | None = None
    title: DayTitle
    notes: DayNotes | None = Field(default=None, description="Description / trainer instructions.")
    is_rest_day: bool = False
    items: list[PlanItem] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _rest_day(self) -> PlanDay:
        if self.is_rest_day and self.items:
            raise ValueError("A rest/recovery day cannot contain exercises.")
        return self


class PlanDetails(RequestSchema):
    name: PlanName
    description: LongText | None = None
    goal: WorkoutGoal
    difficulty: Difficulty
    duration_weeks: int = Field(ge=1, le=52)
    days_per_week: int = Field(ge=1, le=7, description="Training (non-rest) days per week.")
    trainer_notes: LongText | None = None


class PlanContent(PlanDetails):
    days: list[PlanDay] = Field(default_factory=list, max_length=7)

    @model_validator(mode="after")
    def _keys_unique(self) -> PlanContent:
        day_keys = [d.key for d in self.days if d.key]
        item_keys = [i.key for d in self.days for i in d.items if i.key]
        if len(set(day_keys)) != len(day_keys) or len(set(item_keys)) != len(item_keys):
            raise ValueError("Day and exercise keys must be unique.")
        return self


class PlanCreate(PlanContent):
    """New plans start as drafts. `days` may be empty and filled in the builder."""


class DraftSave(RequestSchema):
    revision: int = Field(ge=0, description="The plan revision you edited (409 if stale).")
    content: PlanContent


class RevisionOnly(RequestSchema):
    revision: int = Field(ge=0)


class DayAdd(RevisionOnly):
    day: PlanDay
    position: int | None = Field(default=None, ge=1, le=7, description="1-based; default last.")


class DayOrder(RevisionOnly):
    day_keys: list[uuid.UUID] = Field(min_length=1, max_length=7)


class ItemAdd(RevisionOnly):
    item: PlanItem
    position: int | None = Field(default=None, ge=1, le=50)


class ItemUpdate(RevisionOnly):
    item: PlanItem


class ItemMove(RevisionOnly):
    to_day_key: uuid.UUID
    position: int | None = Field(default=None, ge=1, le=50, description="1-based; default last.")


class DuplicateRequest(RequestSchema):
    name: PlanName | None = None


# --- Responses ----------------------------------------------------------------------------------


class ExerciseRef(ResponseSchema):
    id: uuid.UUID
    name: str
    category: ExerciseCategory | None = None
    source: Literal["system", "gym"] | None = None
    is_active: bool | None = None


class PlanItemOut(ResponseSchema):
    key: uuid.UUID
    position: int
    exercise: ExerciseRef
    sets: int
    reps_min: int | None
    reps_max: int | None
    load_kg: Decimal | None
    rest_seconds: int
    duration_seconds: int | None
    notes: str | None


class PlanDayOut(ResponseSchema):
    key: uuid.UUID
    day_number: int
    title: str
    notes: str | None
    is_rest_day: bool
    items: list[PlanItemOut]


class PlanContentOut(ResponseSchema):
    name: str
    description: str | None
    goal: WorkoutGoal
    difficulty: Difficulty
    duration_weeks: int
    days_per_week: int
    trainer_notes: str | None
    days: list[PlanDayOut]
    disclaimer: str | None = Field(description="Shown for rehabilitation-oriented plans.")


class TrainerRef(ResponseSchema):
    id: uuid.UUID
    full_name: str


class PlanOut(ResponseSchema):
    id: uuid.UUID
    name: str
    goal: WorkoutGoal
    difficulty: Difficulty
    status: PlanStatus
    current_version: int = Field(description="Latest published version (0 = never published).")
    has_draft: bool
    revision: int
    owner_trainer: TrainerRef | None
    can_edit: bool
    published_at: datetime | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PlanVersionSummary(ResponseSchema):
    version: int
    name: str
    goal: WorkoutGoal
    difficulty: Difficulty
    created_at: datetime
    created_by_name: str | None


class PlanVersionOut(PlanVersionSummary):
    content: PlanContentOut


class PlanDetailOut(PlanOut):
    draft: PlanContentOut | None
    published: PlanVersionOut | None
    publish_issues: list[str] = Field(
        description="What must be fixed before the draft can be published (empty = ready)."
    )
