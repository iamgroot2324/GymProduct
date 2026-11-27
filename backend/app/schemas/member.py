from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.models.member import Gender, MemberStatus
from app.schemas.common import EmailAddress, PersonName, RequestSchema, _clean_text
from app.schemas.gym import Phone

MEMBER_CODE_PATTERN = r"^[A-Z0-9][A-Z0-9-]{0,19}$"


def _upper_strip(value: Any) -> Any:
    return value.strip().upper() if isinstance(value, str) else value


MemberCode = Annotated[
    str, BeforeValidator(_upper_strip), StringConstraints(pattern=MEMBER_CODE_PATTERN)
]
Address = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=300),
    AfterValidator(_clean_text),
]
Reason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=300),
    AfterValidator(_clean_text),
]
# Notes may span several lines, so only length is limited (they are rendered as plain text).
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


def _validate_birth_date(value: date | None) -> date | None:
    if value is None:
        return value
    # +1 day tolerance: "today" differs across time zones.
    if value > datetime.now(UTC).date() + timedelta(days=1):
        raise ValueError("Date of birth cannot be in the future.")
    if value.year < 1900:
        raise ValueError("Date of birth must be after 1900.")
    return value


BirthDate = Annotated[date, AfterValidator(_validate_birth_date)]


class _MemberFields(RequestSchema):
    email: EmailAddress | None = None
    phone: Phone | None = None
    date_of_birth: BirthDate | None = None
    gender: Gender | None = None
    address: Address | None = None
    emergency_contact_name: PersonName | None = None
    emergency_contact_phone: Phone | None = None
    notes: Notes | None = None


class MemberCreate(_MemberFields):
    full_name: PersonName
    # Defaults to "today" in the gym's time zone.
    joined_on: date | None = None
    # Optional custom code (e.g. from an existing card system); generated when omitted.
    member_code: MemberCode | None = None

    @model_validator(mode="after")
    def _needs_contact(self) -> MemberCreate:
        if not self.email and not self.phone:
            raise ValueError("Provide at least an email address or a phone number.")
        return self


class MemberUpdate(_MemberFields):
    """Partial update; only fields present in the body change. Status has its own endpoint."""

    full_name: PersonName | None = None
    joined_on: date | None = None

    @field_validator("full_name", "joined_on", mode="before")
    @classmethod
    def _required_not_null(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("cannot be null")
        return value

    @model_validator(mode="after")
    def _at_least_one_field(self) -> MemberUpdate:
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        return self


class MemberStatusUpdate(RequestSchema):
    status: MemberStatus
    reason: Reason | None = None


MembershipState = Literal["active", "grace", "upcoming", "expired", "none"]


class MembershipSummary(BaseModel):
    """Whether the member currently has a valid subscription (no financial data)."""

    status: MembershipState
    subscription_id: uuid.UUID | None = None
    plan_name: str | None = None
    start_date: date | None = None
    end_date: date | None = None


class MemberOut(BaseModel):
    """Contact fields (email, phone, address) are null when the caller's role may not see
    them (`contact_visible` is false); `notes` is null without the `members:notes` permission."""

    id: uuid.UUID
    member_code: str
    full_name: str
    email: str | None
    phone: str | None
    address: str | None
    date_of_birth: date | None
    gender: Gender | None
    emergency_contact_name: str | None
    emergency_contact_phone: str | None
    joined_on: date
    status: MemberStatus
    status_reason: str | None
    status_changed_at: datetime | None
    has_photo: bool
    notes: str | None
    contact_visible: bool
    membership: MembershipSummary
    created_at: datetime
    updated_at: datetime


class MemberStats(BaseModel):
    total: int
    active: int
    inactive: int
    suspended: int
    new_this_month: int
    active_memberships: int = Field(
        description="Members with a current subscription (incl. grace)."
    )
    expired_memberships: int = Field(description="Members whose last subscription has expired.")
    expiring_soon: int = Field(description="Current subscriptions ending within 7 days.")
    active_subscriptions: int


MemberSort = Literal[
    "full_name",
    "-full_name",
    "joined_on",
    "-joined_on",
    "member_code",
    "-member_code",
    "created_at",
    "-created_at",
]
MembershipFilter = Literal["active", "expired", "none"]
