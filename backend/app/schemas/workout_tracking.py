"""Workout tracking schemas (Milestone 5, stage 6). The planned prescription comes from the
immutable plan version; the actual performance is recorded separately."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import Field, StringConstraints, field_validator, model_validator

from app.models import ExerciseLogStatus, WorkoutLogStatus
from app.schemas.common import RequestSchema, ResponseSchema

Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
SkipReason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class WorkoutStart(RequestSchema):
    assignment_id: uuid.UUID
    day_number: int = Field(ge=1, le=7)


class SetRecord(RequestSchema):
    """Actual performance for one set. At least one value is required."""

    reps: int | None = Field(default=None, ge=0, le=1000)
    weight_kg: Decimal | None = Field(default=None, ge=0, le=1000, max_digits=6, decimal_places=2)
    duration_seconds: int | None = Field(default=None, ge=0, le=14400)

    @field_validator("weight_kg")
    @classmethod
    def _two_places(cls, value: Decimal | None) -> Decimal | None:
        return None if value is None else value.quantize(Decimal("0.01"))

    @model_validator(mode="after")
    def _something(self) -> SetRecord:
        if self.reps is None and self.weight_kg is None and self.duration_seconds is None:
            raise ValueError("Record reps, weight or duration for the set.")
        return self


class ExerciseSkip(RequestSchema):
    reason: SkipReason | None = None


class WorkoutComplete(RequestSchema):
    notes: Note | None = Field(default=None, description="Your own notes about this workout.")


# --- Responses ----------------------------------------------------------------------------------


class PlannedOut(ResponseSchema):
    sets: int
    reps_min: int | None
    reps_max: int | None
    load_kg: Decimal | None
    rest_seconds: int
    duration_seconds: int | None
    notes: str | None


class SetOut(ResponseSchema):
    set_number: int
    reps: int | None
    weight_kg: Decimal | None
    duration_seconds: int | None
    recorded_at: datetime


class ExerciseRefOut(ResponseSchema):
    id: uuid.UUID
    name: str


class WorkoutExerciseOut(ResponseSchema):
    id: uuid.UUID = Field(description="Exercise log id (use it to record sets).")
    position: int
    exercise: ExerciseRefOut
    planned: PlannedOut
    status: ExerciseLogStatus | None = Field(description="null = not finished yet.")
    skip_reason: str | None
    completed_at: datetime | None
    sets: list[SetOut]


class WorkoutTotals(ResponseSchema):
    exercises_total: int
    exercises_completed: int
    exercises_skipped: int
    sets_recorded: int
    total_volume_kg: Decimal = Field(description="Sum of reps x weight over recorded sets.")


class WorkoutSummaryOut(ResponseSchema):
    id: uuid.UUID
    status: WorkoutLogStatus
    workout_date: date
    assignment_id: uuid.UUID
    plan_name: str
    plan_version: int
    day_number: int
    day_title: str
    started_at: datetime
    completed_at: datetime | None
    totals: WorkoutTotals


class WorkoutOut(WorkoutSummaryOut):
    day_notes: str | None
    notes: str | None
    exercises: list[WorkoutExerciseOut]


class PersonalRecord(ResponseSchema):
    exercise: ExerciseRefOut
    heaviest_kg: Decimal | None = Field(description="Heaviest weight lifted for at least 1 rep.")
    heaviest_reps: int | None
    heaviest_on: date | None
    most_reps: int | None = Field(description="Most reps in a single set (any weight).")
    most_reps_on: date | None
    longest_seconds: int | None
    longest_on: date | None


class WeekCount(ResponseSchema):
    week_start: date
    completed: int


class ProgressOut(ResponseSchema):
    completed_total: int
    completed_last_7_days: int
    completed_last_30_days: int
    abandoned_last_30_days: int
    weekly: list[WeekCount] = Field(description="Completed workouts per week (last 8 weeks).")
    weekly_target: int | None = Field(description="Training days per week of the active plan.")
    current_week_completed: int
    personal_records: list[PersonalRecord] = Field(
        description="Per exercise (never mixed across variations); completed workouts only."
    )


class ExerciseHistoryPoint(ResponseSchema):
    workout_id: uuid.UUID
    workout_date: date
    sets: int
    best_weight_kg: Decimal | None
    best_reps: int | None
    volume_kg: Decimal
    longest_seconds: int | None
