"""Schemas for billing settings, invoices, payments, refunds, gateways, reports and
notifications. Money is Decimal (serialized as a JSON string with 2 places)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.models import InvoiceStatus, PaymentMethod, PaymentRecordStatus
from app.schemas.common import RequestSchema, _clean_text

PositiveMoney = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
Reason = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=300),
    AfterValidator(_clean_text),
]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
IdempotencyKey = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=8, max_length=100, pattern=r"^[A-Za-z0-9._:-]+$"
    ),
]


# --- Billing settings ----------------------------------------------------------------------


class BillingSettingsOut(BaseModel):
    business_name: str | None
    business_address: str | None
    tax_id_label: str
    tax_id: str | None
    tax_label: str
    tax_rate: Decimal
    invoice_prefix: str
    receipt_prefix: str
    invoice_due_days: int
    invoice_footer: str | None
    bank_details: str | None
    enabled_methods: list[str]
    other_method_labels: list[str]
    reminders_enabled: bool
    email_reminders_enabled: bool
    expiry_reminder_days: int
    due_reminder_days: int


Prefix = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=12, pattern=r"^[A-Za-z0-9/_-]+$"
    ),
]


class BillingSettingsUpdate(RequestSchema):
    business_name: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=150)] | None
    ) = None
    business_address: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None
    ) = None
    tax_id_label: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)] | None
    ) = None
    tax_id: Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)] | None = None
    tax_label: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)] | None
    ) = None
    tax_rate: Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)] | None = None
    invoice_prefix: Prefix | None = None
    receipt_prefix: Prefix | None = None
    invoice_due_days: Annotated[int, Field(ge=0, le=365)] | None = None
    invoice_footer: Note | None = None
    bank_details: Note | None = None
    enabled_methods: list[PaymentMethod] | None = None
    other_method_labels: (
        Annotated[
            list[
                Annotated[
                    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
                ]
            ],
            Field(max_length=10),
        ]
        | None
    ) = None
    reminders_enabled: bool | None = None
    email_reminders_enabled: bool | None = None
    expiry_reminder_days: Annotated[int, Field(ge=1, le=60)] | None = None
    due_reminder_days: Annotated[int, Field(ge=1, le=60)] | None = None

    @field_validator(
        "tax_id_label",
        "tax_label",
        "tax_rate",
        "invoice_prefix",
        "receipt_prefix",
        "invoice_due_days",
        "enabled_methods",
        "other_method_labels",
        "reminders_enabled",
        "email_reminders_enabled",
        "expiry_reminder_days",
        "due_reminder_days",
        mode="before",
    )
    @classmethod
    def _not_null(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("cannot be null")
        return value

    @model_validator(mode="after")
    def _non_empty(self) -> BillingSettingsUpdate:
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update.")
        return self


class GatewayStatusOut(BaseModel):
    provider: Literal["esewa", "khalti"]
    configured: bool = Field(description="Merchant credentials are set on the server.")
    environment: Literal["sandbox", "production"]
    enabled_for_gym: bool
    documentation: str


# --- Invoices ---------------------------------------------------------------------------------


class InvoiceItemOut(BaseModel):
    description: str
    quantity: int
    unit_price: Decimal
    discount: Decimal
    line_total: Decimal
    period_start: date | None
    period_end: date | None


class InvoiceOut(BaseModel):
    id: uuid.UUID
    invoice_number: str
    status: InvoiceStatus = Field(
        description="Effective status; 'overdue' is derived from the due date."
    )
    member_id: uuid.UUID
    member_name: str
    member_code: str
    member_email: str | None
    member_phone: str | None
    subscription_id: uuid.UUID | None
    issue_date: date
    due_date: date
    currency: str
    subtotal: Decimal
    discount_total: Decimal
    taxable_amount: Decimal
    tax_label: str
    tax_rate: Decimal
    tax_amount: Decimal
    total: Decimal
    amount_paid: Decimal
    balance_due: Decimal
    pending_amount: Decimal = Field(description="Money in pending payments (not yet received).")
    business_name: str
    business_address: str | None
    tax_id_label: str
    tax_id: str | None
    notes: str | None
    footer: str | None
    cancelled_at: datetime | None
    cancellation_reason: str | None
    created_at: datetime
    items: list[InvoiceItemOut] = []


class InvoiceUpdate(RequestSchema):
    due_date: date | None = None
    notes: Note | None = None

    @model_validator(mode="after")
    def _non_empty(self) -> InvoiceUpdate:
        if not self.model_fields_set:
            raise ValueError("Provide due_date and/or notes.")
        return self


class ReasonRequest(RequestSchema):
    reason: Reason


# --- Payments ---------------------------------------------------------------------------------

OfflineMethod = Literal["cash", "bank_transfer", "other"]


class PaymentCreate(RequestSchema):
    method: OfflineMethod
    amount: PositiveMoney
    method_label: ShortText | None = Field(default=None, description="Required for method 'other'.")
    reference: ShortText | None = Field(
        default=None, description="Bank transaction reference (required for transfers)."
    )
    paid_on: date | None = Field(default=None, description="Defaults to today (gym time zone).")
    notes: Note | None = None
    idempotency_key: IdempotencyKey | None = None


class OnlinePaymentCreate(RequestSchema):
    provider: Literal["esewa", "khalti"]
    amount: PositiveMoney | None = Field(
        default=None, description="Defaults to the outstanding balance."
    )
    idempotency_key: IdempotencyKey | None = None


class RefundCreate(RequestSchema):
    amount: PositiveMoney
    reason: Reason
    reference: ShortText | None = None


class PaymentMemberOut(BaseModel):
    id: uuid.UUID
    member_code: str
    full_name: str


class PaymentOut(BaseModel):
    id: uuid.UUID
    member: PaymentMemberOut
    invoice_id: uuid.UUID
    invoice_number: str
    subscription_id: uuid.UUID | None
    method: PaymentMethod
    method_label: str | None
    status: PaymentRecordStatus
    amount: Decimal
    refunded_amount: Decimal
    net_amount: Decimal
    currency: str
    reference: str | None
    provider_reference: str | None
    provider_transaction_id: str | None
    receipt_number: str | None
    paid_at: datetime | None
    notes: str | None
    failure_reason: str | None
    has_proof: bool
    recorded_by_user_id: uuid.UUID | None
    verified_by_user_id: uuid.UUID | None
    verified_at: datetime | None
    created_at: datetime


class RefundOut(BaseModel):
    id: uuid.UUID
    amount: Decimal
    reason: str
    reference: str | None
    refunded_at: datetime
    refunded_by_user_id: uuid.UUID | None


class PaymentDetailOut(PaymentOut):
    refunds: list[RefundOut]


class CheckoutOut(BaseModel):
    method: Literal["GET", "POST"]
    url: str
    fields: dict[str, str]


class OnlineCheckoutOut(BaseModel):
    payment: PaymentOut
    checkout: CheckoutOut = Field(
        description="Send the browser here (POST = auto-submit a form with `fields`)."
    )


class VerifyOut(BaseModel):
    payment: PaymentOut
    outcome: str


# --- Reports -------------------------------------------------------------------------------------


class MethodBreakdown(BaseModel):
    method: str
    label: str | None
    count: int
    gross: Decimal
    net: Decimal


class PlanRevenue(BaseModel):
    plan_name: str
    payments: int
    net: Decimal


class FinanceSummary(BaseModel):
    currency: str
    date_from: date
    date_to: date
    collected_gross: Decimal = Field(
        description="Money received in the period (completed payments)."
    )
    refunded: Decimal
    collected_net: Decimal
    successful_transactions: int
    net_today: Decimal
    net_this_week: Decimal
    net_this_month: Decimal
    invoiced: Decimal = Field(description="Billed in the period (not necessarily paid).")
    outstanding: Decimal = Field(description="Unpaid balances of open invoices, as of now.")
    overdue: Decimal
    pending_bank_transfers: int
    pending_bank_transfer_amount: Decimal
    pending_online_payments: int
    methods: list[MethodBreakdown]
    top_plans: list[PlanRevenue]


class RevenuePoint(BaseModel):
    period: date
    collected: Decimal
    refunded: Decimal
    net: Decimal
    transactions: int


# --- Notifications -----------------------------------------------------------------------------


class NotificationOut(BaseModel):
    id: uuid.UUID
    member_id: uuid.UUID | None
    kind: str
    channel: str
    subject: str
    body: str
    status: str
    attempts: int
    last_error: str | None
    related_type: str | None
    related_id: uuid.UUID | None
    created_at: datetime
    sent_at: datetime | None
    read_at: datetime | None


class NotificationPreferenceOut(BaseModel):
    member_id: uuid.UUID
    email_reminders: bool
    consent_recorded_at: datetime | None


class NotificationPreferenceUpdate(RequestSchema):
    email_reminders: bool


class ReminderRunOut(BaseModel):
    created: int
    emails_queued: int
    emails_sent: int = 0
    emails_failed: int = 0
    disabled: int = 0
