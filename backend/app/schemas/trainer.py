"""Trainer management schemas (Milestone 5, stage 2)."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from itertools import pairwise
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StringConstraints, field_validator, model_validator

from app.models import EmploymentStatus
from app.schemas.common import (
    EmailAddress,
    PersonName,
    RequestSchema,
    ResponseSchema,
    Text100,
    Text200,
)

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]
Bio = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Phone = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=5, max_length=32, pattern=r"^\+?[0-9 ()-]+$"
    ),
]


class Qualification(RequestSchema):
    """A qualification or certification (e.g. "ACE Personal Trainer", "First Aid")."""

    name: Text200
    issuer: Text200 | None = None
    year: int | None = Field(default=None, ge=1950, le=2100)
    expires_on: date | None = None
    kind: Literal["qualification", "certification"] = "certification"


def _dedupe(values: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for value in values:
        seen.setdefault(value.casefold(), value)
    return list(seen.values())


class _TrainerFields(RequestSchema):
    phone: Phone | None = None
    specializations: list[Text100] = Field(default_factory=list, max_length=20)
    qualifications: list[Qualification] = Field(default_factory=list, max_length=30)
    experience_years: int | None = Field(default=None, ge=0, le=70)
    bio: Bio | None = None
    joining_date: date | None = None

    @field_validator("specializations")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        return _dedupe(value)


class TrainerCreate(_TrainerFields):
    full_name: PersonName
    email: EmailAddress


class TrainerUpdate(RequestSchema):
    """Partial update: only fields present in the body change (null clears optional ones)."""

    full_name: PersonName | None = None
    email: EmailAddress | None = None
    phone: Phone | None = None
    specializations: list[Text100] | None = Field(default=None, max_length=20)
    qualifications: list[Qualification] | None = Field(default=None, max_length=30)
    experience_years: int | None = Field(default=None, ge=0, le=70)
    bio: Bio | None = None
    joining_date: date | None = None

    @field_validator("specializations")
    @classmethod
    def _unique(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _dedupe(value)


class TrainerStatusChange(RequestSchema):
    status: EmploymentStatus
    reason: Reason | None = Field(
        default=None, description="Required when suspending or deactivating."
    )

    @model_validator(mode="after")
    def _reason_required(self) -> TrainerStatusChange:
        if self.status is not EmploymentStatus.ACTIVE and not self.reason:
            raise ValueError("A reason is required to suspend or deactivate a trainer.")
        return self


class TrainerAccountOut(ResponseSchema):
    state: Literal["linked", "invited", "not_linked"]
    membership_status: str | None = None
    invitation_status: str | None = None
    invitation_expires_at: datetime | None = None


class TrainerOut(ResponseSchema):
    id: uuid.UUID
    full_name: str
    email: str
    phone: str | None
    specializations: list[str]
    qualifications: list[dict[str, object]]
    experience_years: int | None
    bio: str | None
    employment_status: EmploymentStatus
    joining_date: date | None
    has_photo: bool
    account: TrainerAccountOut
    active_members: int
    created_at: datetime
    updated_at: datetime


class TrainerInviteOut(ResponseSchema):
    invite_url: str = Field(description="Shown once; share it if email delivery is disabled.")
    email: str
    email_delivery: Literal["queued", "disabled"]
    expires_at: datetime


class StatusEventOut(ResponseSchema):
    id: uuid.UUID
    from_status: str | None
    to_status: str
    reason: str | None
    actor_name: str | None
    occurred_at: datetime


# --- Availability -------------------------------------------------------------------------------


class AvailabilitySlot(RequestSchema):
    weekday: int = Field(ge=1, le=7, description="ISO weekday: 1 = Monday ... 7 = Sunday.")
    start_time: time = Field(description="Gym-local wall-clock time (HH:MM).")
    end_time: time

    @model_validator(mode="after")
    def _valid(self) -> AvailabilitySlot:
        for value in (self.start_time, self.end_time):
            if value.tzinfo is not None:
                raise ValueError("Times are gym-local; do not include a UTC offset.")
            if value.second or value.microsecond or value.minute % 5:
                raise ValueError("Times must be on a 5-minute boundary (HH:MM).")
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time (no overnight slots).")
        return self


class AvailabilityUpdate(RequestSchema):
    slots: list[AvailabilitySlot] = Field(max_length=28)

    @model_validator(mode="after")
    def _no_overlap(self) -> AvailabilityUpdate:
        ordered = sorted(self.slots, key=lambda s: (s.weekday, s.start_time))
        for before, after in pairwise(ordered):
            if before.weekday == after.weekday and after.start_time < before.end_time:
                raise ValueError(
                    f"Slots overlap on weekday {after.weekday} "
                    f"({before.start_time:%H:%M}-{before.end_time:%H:%M} and "
                    f"{after.start_time:%H:%M}-{after.end_time:%H:%M})."
                )
        return self


class AvailabilitySlotOut(ResponseSchema):
    weekday: int
    start_time: time
    end_time: time


class AvailabilityOut(ResponseSchema):
    timezone: str = Field(description="The gym's IANA time zone; slot times are local to it.")
    slots: list[AvailabilitySlotOut]


class TimeOffCreate(RequestSchema):
    starts_at: AwareDatetime = Field(description="Must include a UTC offset.")
    ends_at: AwareDatetime
    reason: Reason | None = None

    @model_validator(mode="after")
    def _valid(self) -> TimeOffCreate:
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at.")
        if (self.ends_at - self.starts_at).days > 90:
            raise ValueError("A single unavailable period can be at most 90 days.")
        return self


class TimeOffOut(ResponseSchema):
    id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    reason: str | None
    created_at: datetime


# --- Members & statistics -----------------------------------------------------------------------


class TrainerMemberLinkCreate(RequestSchema):
    member_id: uuid.UUID


class TrainerMemberLinkEnd(RequestSchema):
    reason: Reason


class LinkedMemberOut(ResponseSchema):
    """What trainers see of an assigned member: identity only, no contact details."""

    id: uuid.UUID
    member_code: str
    full_name: str
    status: str
    has_photo: bool


class TrainerMemberLinkOut(ResponseSchema):
    id: uuid.UUID
    trainer_id: uuid.UUID
    trainer_name: str
    member: LinkedMemberOut
    status: Literal["active", "ended"]
    started_at: datetime
    ended_at: datetime | None
    end_reason: str | None


class TrainerStats(ResponseSchema):
    employment_status: EmploymentStatus
    active_members: int
    upcoming_sessions: int = Field(description="Scheduled sessions from now on.")
    sessions_next_7_days: int
    booked_hours_next_7_days: float
    completed_sessions_30_days: int
    no_show_sessions_30_days: int
    cancelled_sessions_30_days: int
    completed_sessions_total: int
    active_workout_assignments: int
    weekly_available_hours: float


class UpcomingSessionOut(ResponseSchema):
    id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    member_id: uuid.UUID
    member_name: str


class TrainerDashboard(ResponseSchema):
    trainer: TrainerOut
    stats: TrainerStats
    next_sessions: list[UpcomingSessionOut] = Field(description="Up to 5 upcoming sessions.")
