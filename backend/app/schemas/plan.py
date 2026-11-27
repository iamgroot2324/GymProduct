from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.periods import MAX_DURATION, DurationUnit
from app.schemas.common import RequestSchema, ResponseSchema, UpperAlpha3, _clean_text

# Money: exact decimals with at most 2 places, never floats. Serialized as a JSON string.
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]

PlanName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
    AfterValidator(_clean_text),
]
Benefit = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_clean_text),
]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
Restrictions = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
GracePeriod = Annotated[int, Field(ge=0, le=90)]
MaxVisits = Annotated[int, Field(ge=1, le=10_000)]


def check_duration(value: int, unit: DurationUnit) -> None:
    limit = MAX_DURATION[unit]
    if value < 1 or value > limit:
        raise ValueError(f"Duration must be between 1 and {limit} {unit.value}.")


class PlanCreate(RequestSchema):
    name: PlanName
    description: Description | None = None
    price: Money
    currency: UpperAlpha3 | None = Field(
        default=None, description="Defaults to the gym's currency."
    )
    duration_value: int
    duration_unit: DurationUnit
    grace_period_days: GracePeriod = 0
    max_visits: MaxVisits | None = None
    access_restrictions: Restrictions | None = None
    benefits: Annotated[list[Benefit], Field(default_factory=list, max_length=20)]
    is_active: bool = True

    @model_validator(mode="after")
    def _duration_in_range(self) -> PlanCreate:
        check_duration(self.duration_value, self.duration_unit)
        return self


class PlanUpdate(RequestSchema):
    name: PlanName | None = None
    description: Description | None = None
    price: Money | None = None
    currency: UpperAlpha3 | None = None
    duration_value: Annotated[int, Field(ge=1)] | None = None
    duration_unit: DurationUnit | None = None
    grace_period_days: GracePeriod | None = None
    max_visits: MaxVisits | None = None
    access_restrictions: Restrictions | None = None
    benefits: Annotated[list[Benefit], Field(max_length=20)] | None = None

    @field_validator(
        "name",
        "price",
        "currency",
        "duration_value",
        "duration_unit",
        "grace_period_days",
        "benefits",
        mode="before",
    )
    @classmethod
    def _required_not_null(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("cannot be null")
        return value

    @model_validator(mode="after")
    def _at_least_one_field(self) -> PlanUpdate:
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        if self.duration_value is not None and self.duration_unit is not None:
            check_duration(self.duration_value, self.duration_unit)
        return self


class PlanOut(ResponseSchema):
    id: uuid.UUID
    name: str
    description: str | None
    price: Decimal
    currency: str
    duration_value: int
    duration_unit: DurationUnit
    grace_period_days: int
    max_visits: int | None
    access_restrictions: str | None
    benefits: list[str]
    is_active: bool
    created_at: datetime
    updated_at: datetime


class PlanTemplate(BaseModel):
    key: str
    name: str
    duration_value: int
    duration_unit: DurationUnit


class PlanQuote(BaseModel):
    """What a subscription to this plan would cover and cost (nothing is created)."""

    plan_id: uuid.UUID
    start_date: date
    end_date: date
    grace_end_date: date
    price: Decimal
    discount_amount: Decimal
    final_amount: Decimal
    currency: str
