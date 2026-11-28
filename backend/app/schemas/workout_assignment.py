"""Member workout assignment schemas (Milestone 5, stage 5)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from app.models import AssignmentKind, AssignmentStatus
from app.schemas.common import RequestSchema, ResponseSchema
from app.schemas.workout_plan import PlanVersionOut

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]
Instructions = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]


class AssignmentCreate(RequestSchema):
    member_id: uuid.UUID
    plan_id: uuid.UUID
    version: int | None = Field(
        default=None, ge=1, description="Published version to assign (default: the latest)."
    )
    kind: AssignmentKind = Field(
        default=AssignmentKind.GENERAL,
        description="personal = one-to-one personal training (needs a trainer).",
    )
    trainer_id: uuid.UUID | None = Field(
        default=None, description="Trainers assigning a plan are always the trainer themself."
    )
    start_date: date | None = Field(default=None, description="Default: today (gym time zone).")
    end_date: date | None = Field(default=None, description="Default: start + plan duration.")
    instructions: Instructions | None = Field(default=None, description="Member-specific notes.")

    @model_validator(mode="after")
    def _dates(self) -> AssignmentCreate:
        if self.start_date and self.end_date:
            if self.end_date < self.start_date:
                raise ValueError("end_date must not be before start_date.")
            if (self.end_date - self.start_date).days > 730:
                raise ValueError("An assignment can last at most two years.")
        return self


class StatusReason(RequestSchema):
    reason: Reason


class OptionalReason(RequestSchema):
    reason: Reason | None = None


class AssignmentMemberRef(ResponseSchema):
    id: uuid.UUID
    member_code: str
    full_name: str


class AssignmentTrainerRef(ResponseSchema):
    id: uuid.UUID
    full_name: str


class AssignmentPlanRef(ResponseSchema):
    id: uuid.UUID
    name: str = Field(description="The plan's current name.")
    version: int = Field(description="The published version assigned (never changes).")
    version_name: str = Field(description="The plan name as of the assigned version.")
    latest_version: int
    newer_version_available: bool


class AssignmentOut(ResponseSchema):
    id: uuid.UUID
    member: AssignmentMemberRef
    plan: AssignmentPlanRef
    trainer: AssignmentTrainerRef | None
    kind: AssignmentKind
    status: AssignmentStatus
    status_reason: str | None
    start_date: date
    end_date: date
    instructions: str | None
    can_manage: bool
    created_at: datetime
    updated_at: datetime


class AssignmentEventOut(ResponseSchema):
    id: uuid.UUID
    action: str
    reason: str | None
    actor_name: str | None
    occurred_at: datetime
    details: dict[str, object]


class AssignmentDetailOut(AssignmentOut):
    history: list[AssignmentEventOut]
    plan_version: PlanVersionOut


class MyAssignmentOut(ResponseSchema):
    """What a member sees of their own assignment (no staff-written reasons or history)."""

    id: uuid.UUID
    plan_name: str
    version: int
    trainer_name: str | None
    kind: AssignmentKind
    status: AssignmentStatus
    start_date: date
    end_date: date
    instructions: str | None
    assigned_at: datetime


class MyAssignmentDetailOut(MyAssignmentOut):
    plan_version: PlanVersionOut


AssignmentStatusFilter = Literal["active", "paused", "ended", "open"]
