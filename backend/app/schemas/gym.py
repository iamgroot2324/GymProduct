from __future__ import annotations

import uuid
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Any
from zoneinfo import available_timezones

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.rbac import GymRole, Permission
from app.models.gym import GymStatus
from app.models.membership import MembershipStatus
from app.schemas.common import (
    EmailAddress,
    EntityName,
    RequestSchema,
    ResponseSchema,
    Text20,
    Text100,
    Text200,
    UpperAlpha2,
    UpperAlpha3,
)


@lru_cache(maxsize=1)
def _timezones() -> frozenset[str]:
    return frozenset(available_timezones())


def _validate_timezone(value: str) -> str:
    if value not in _timezones():
        raise ValueError("must be a valid IANA time zone name, e.g. 'Asia/Kathmandu' or 'UTC'")
    return value


Timezone = Annotated[
    str, StringConstraints(strip_whitespace=True), AfterValidator(_validate_timezone)
]
Phone = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=32, pattern=r"^\+?[0-9][0-9 ()\-]{5,30}$"),
]


class GymCreate(RequestSchema):
    name: EntityName
    timezone: Timezone = "UTC"
    currency: UpperAlpha3
    country_code: UpperAlpha2 | None = None
    phone: Phone | None = None
    email: EmailAddress | None = None
    address_line1: Text200 | None = None
    address_line2: Text200 | None = None
    city: Text100 | None = None
    state: Text100 | None = None
    postal_code: Text20 | None = None


class GymUpdate(RequestSchema):
    """Partial update: only fields present in the request body are changed."""

    name: EntityName | None = None
    timezone: Timezone | None = None
    currency: UpperAlpha3 | None = None
    country_code: UpperAlpha2 | None = None
    phone: Phone | None = None
    email: EmailAddress | None = None
    address_line1: Text200 | None = None
    address_line2: Text200 | None = None
    city: Text100 | None = None
    state: Text100 | None = None
    postal_code: Text20 | None = None

    @field_validator("name", "timezone", "currency", mode="before")
    @classmethod
    def _required_fields_not_null(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("cannot be null")
        return value

    @model_validator(mode="after")
    def _at_least_one_field(self) -> GymUpdate:
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        return self


class GymOut(ResponseSchema):
    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    timezone: str
    currency: str
    country_code: str | None
    phone: str | None
    email: str | None
    address_line1: str | None
    address_line2: str | None
    city: str | None
    state: str | None
    postal_code: str | None
    status: GymStatus
    created_at: datetime
    updated_at: datetime


class GymSummary(ResponseSchema):
    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    status: GymStatus
    timezone: str
    currency: str


class MembershipOut(BaseModel):
    """The caller's access to one gym. `permissions` is computed server-side from the role;
    clients may use it to tailor the UI, but every endpoint re-checks on the server."""

    id: uuid.UUID
    role: GymRole
    status: MembershipStatus
    permissions: list[Permission]
    gym: GymSummary
    member_id: uuid.UUID | None = Field(
        default=None, description="For member-app logins: the linked member record."
    )
