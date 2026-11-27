from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, StringConstraints

from app.core.periods import DurationUnit
from app.models.subscription import PaymentStatus, SubscriptionStatus
from app.schemas.common import RequestSchema, _clean_text
from app.schemas.plan import Money

CancellationReason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
    AfterValidator(_clean_text),
]


class SubscriptionCreate(RequestSchema):
    plan_id: uuid.UUID
    start_date: date | None = None  # defaults to today in the gym's time zone
    discount_amount: Money = Decimal("0.00")


class SubscriptionRenew(RequestSchema):
    plan_id: uuid.UUID | None = None  # defaults to the plan being renewed
    start_date: date | None = None  # defaults to the day after it ends (or today if expired)
    discount_amount: Money = Decimal("0.00")


class SubscriptionCancel(RequestSchema):
    reason: CancellationReason


class SubscriptionMember(BaseModel):
    id: uuid.UUID
    member_code: str
    full_name: str


class SubscriptionOut(BaseModel):
    id: uuid.UUID
    member: SubscriptionMember
    plan_id: uuid.UUID
    plan_name: str
    duration_value: int
    duration_unit: DurationUnit
    grace_period_days: int
    start_date: date
    end_date: date
    grace_end_date: date
    price: Decimal
    discount_amount: Decimal
    final_amount: Decimal
    currency: str
    payment_status: PaymentStatus
    status: SubscriptionStatus
    renewed_from_id: uuid.UUID | None
    cancelled_at: datetime | None
    cancellation_reason: str | None
    created_at: datetime
