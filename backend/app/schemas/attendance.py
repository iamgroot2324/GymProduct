"""Attendance request/response models (Milestone 4).

Timestamps are UTC (ISO 8601 with offset); clients display them in the gym's time zone
(`GymSummary.timezone`). Member data is limited to what front-desk staff need.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, StringConstraints

from app.models import AttendanceMethod, AttendanceStatus
from app.schemas.common import RequestSchema, _clean_text

Reason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=3, max_length=300),
    AfterValidator(_clean_text),
]
OptionalNote = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=300),
    AfterValidator(_clean_text),
]


# --- Requests ---------------------------------------------------------------------------------


class ScanRequest(RequestSchema):
    payload: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ] = Field(description="The text of the scanned QR code (`gnx1.<token>`).")


class ManualCheckInRequest(RequestSchema):
    member_id: uuid.UUID
    reason: Reason = Field(description="Why the QR code was not used (e.g. phone not available).")


class CheckOutRequest(RequestSchema):
    note: OptionalNote | None = None


class MemberCheckOutRequest(RequestSchema):
    member_id: uuid.UUID
    note: OptionalNote | None = None


class CorrectionRequest(RequestSchema):
    check_in_at: AwareDatetime | None = None
    check_out_at: AwareDatetime | None = None
    reason: Reason


class VoidRequest(RequestSchema):
    reason: Reason


# --- Responses --------------------------------------------------------------------------------


class AttendanceMemberOut(BaseModel):
    id: uuid.UUID
    member_code: str
    full_name: str


class AttendanceOut(BaseModel):
    id: uuid.UUID
    member: AttendanceMemberOut
    subscription_id: uuid.UUID | None
    status: AttendanceStatus
    method: AttendanceMethod
    check_in_at: datetime
    check_out_at: datetime | None
    check_out_method: Literal["manual", "auto"] | None
    duration_seconds: int | None
    note: str | None
    checked_in_by_user_id: uuid.UUID | None
    checked_out_by_user_id: uuid.UUID | None
    correction_reason: str | None
    corrected_at: datetime | None
    void_reason: str | None
    voided_at: datetime | None
    created_at: datetime


class AttendanceEventOut(BaseModel):
    action: str
    actor_user_id: uuid.UUID | None
    reason: str | None
    previous: dict[str, Any]
    changes: dict[str, Any]
    occurred_at: datetime


class AttendanceDetailOut(AttendanceOut):
    events: list[AttendanceEventOut]


class CheckInMemberOut(BaseModel):
    """What the scanner shows: enough to recognise the person, nothing more."""

    id: uuid.UUID
    member_code: str
    full_name: str
    has_photo: bool
    membership_status: str
    plan_name: str | None
    valid_until: date | None
    visits_used: int | None
    visits_allowed: int | None
    access_restrictions: str | None


class CheckInResult(BaseModel):
    record: AttendanceOut
    member: CheckInMemberOut
    message: str


class EligibilityOut(BaseModel):
    allowed: bool
    code: str
    message: str
    membership_status: str
    plan_name: str | None
    start_date: date | None
    end_date: date | None
    grace_end_date: date | None
    visits_used: int | None
    visits_allowed: int | None
    access_restrictions: str | None


class QrCredentialOut(BaseModel):
    payload: str = Field(description="Encode this text as the QR code. Single use.")
    expires_at: datetime
    ttl_seconds: int
    server_time: datetime = Field(description="Use to correct for device clock drift.")


class WeeklyVisits(BaseModel):
    week_start: date
    visits: int


class MemberAttendanceSummary(BaseModel):
    total_visits: int
    visits_last_30_days: int
    first_visit_at: datetime | None
    last_visit_at: datetime | None
    average_duration_minutes: float | None
    weekly: list[WeeklyVisits]


class TodayOverview(BaseModel):
    date: date
    visits: int
    unique_visitors: int
    currently_checked_in: int
    scans_accepted: int
    scans_rejected: int


class PeriodVisits(BaseModel):
    period: date
    visits: int
    unique_visitors: int


class HourVisits(BaseModel):
    hour: int = Field(ge=0, le=23, description="Hour of day in the gym's time zone.")
    visits: int


class WeekdayVisits(BaseModel):
    weekday: int = Field(ge=1, le=7, description="ISO weekday: 1 = Monday ... 7 = Sunday.")
    visits: int


class DecliningMember(BaseModel):
    member_id: uuid.UUID
    member_code: str
    full_name: str
    previous_visits: int = Field(description="Visits in the 30 days before the last 30 days.")
    recent_visits: int = Field(description="Visits in the last 30 days.")


class InactiveMember(BaseModel):
    member_id: uuid.UUID
    member_code: str
    full_name: str
    last_visit_at: datetime | None


class AttendanceAnalytics(BaseModel):
    date_from: date
    date_to: date
    total_visits: int
    unique_visitors: int
    repeat_visitors: int
    average_visits_per_member: float
    average_duration_minutes: float | None
    scans_accepted: int
    scans_rejected: int
    daily: list[PeriodVisits]
    weekly: list[PeriodVisits]
    monthly: list[PeriodVisits]
    peak_hours: list[HourVisits]
    weekdays: list[WeekdayVisits]
    declining_members: list[DecliningMember]
    inactive_members: list[InactiveMember]


class MemberAppAccessOut(BaseModel):
    member_id: uuid.UUID
    has_login: bool
    login_email: str | None
    invitation_pending: bool
    invitation_expires_at: datetime | None


class MemberAppInviteOut(BaseModel):
    invite_url: str = Field(description="Shown once. Share it with the member if email is off.")
    email: str
    email_delivery: Literal["queued", "disabled"]
    expires_at: datetime
