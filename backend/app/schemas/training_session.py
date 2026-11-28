"""Personal-training session schemas (Milestone 5, stage 7). Times are UTC instants with an
offset (naive datetimes are rejected); availability is evaluated in the gym's time zone."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from app.models import SessionStatus
from app.schemas.common import RequestSchema, ResponseSchema

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Duration = Annotated[int, Field(ge=15, le=240, multiple_of=5, description="Minutes (15-240).")]


class _Timing(RequestSchema):
    starts_at: AwareDatetime = Field(description="Session start with a UTC offset.")
    duration_minutes: Duration = 60


class SessionBook(_Timing):
    """Staff booking. Trainers book only for members linked to them."""

    trainer_id: uuid.UUID
    member_id: uuid.UUID
    notes: Notes | None = None
    override_reason: Reason | None = Field(
        default=None,
        description="Owners/managers only: book outside the trainer's availability or time off "
        "(never past overlap protection). Recorded in the audit log.",
    )


class MySessionBook(_Timing):
    trainer_id: uuid.UUID
    notes: Notes | None = None


class SessionReschedule(_Timing):
    reason: Reason | None = None
    override_reason: Reason | None = None


class MySessionReschedule(_Timing):
    reason: Reason | None = None


class CancelRequest(RequestSchema):
    reason: Reason


class OutcomeRequest(RequestSchema):
    notes: Notes | None = None


class SlotQuery(RequestSchema):
    date_from: date
    date_to: date

    @model_validator(mode="after")
    def _range(self) -> SlotQuery:
        if self.date_to < self.date_from or (self.date_to - self.date_from).days > 31:
            raise ValueError("Choose a range of at most 31 days.")
        return self


# --- Responses ----------------------------------------------------------------------------------


class SessionPerson(ResponseSchema):
    id: uuid.UUID
    full_name: str


class SessionMember(SessionPerson):
    member_code: str


BookingState = Literal["pending_confirmation", "confirmed", "completed", "cancelled", "no_show"]


class SessionOut(ResponseSchema):
    id: uuid.UUID
    trainer: SessionPerson
    member: SessionMember
    starts_at: datetime
    ends_at: datetime
    duration_minutes: int
    status: SessionStatus
    booking_state: BookingState = Field(description="Status for display (pending/confirmed/...).")
    confirmed_at: datetime | None
    outside_availability: bool
    override_reason: str | None
    cancel_reason: str | None
    cancelled_at: datetime | None
    completed_at: datetime | None
    notes: str | None
    can_manage: bool
    created_at: datetime


class SessionEventOut(ResponseSchema):
    id: uuid.UUID
    action: str
    reason: str | None
    actor_name: str | None
    occurred_at: datetime
    details: dict[str, object]


class SessionDetailOut(SessionOut):
    history: list[SessionEventOut]
    timezone: str


class MySessionOut(ResponseSchema):
    id: uuid.UUID
    trainer_name: str
    trainer_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    duration_minutes: int
    status: SessionStatus
    booking_state: BookingState
    cancel_reason: str | None
    notes: str | None
    can_change: bool = Field(description="Whether you can still cancel or reschedule it.")


class SlotOut(ResponseSchema):
    starts_at: datetime
    ends_at: datetime


class AvailableSlotsOut(ResponseSchema):
    trainer_id: uuid.UUID
    timezone: str
    duration_minutes: int
    slots: list[SlotOut]


class BookableTrainerOut(ResponseSchema):
    id: uuid.UUID
    full_name: str
    specializations: list[str]
    has_photo: bool
