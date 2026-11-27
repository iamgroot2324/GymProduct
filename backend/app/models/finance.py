"""Billing settings, invoices, payments, refunds, payment proofs and gateway events.

Financial rows are never deleted by the application: payments end in a terminal status
(failed/cancelled/refunded) and refunds are separate records. Foreign keys from financial
rows use RESTRICT so history cannot vanish with a member or subscription.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    UniqueConstraint,
    false,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow
from app.models.plan import MONEY

if TYPE_CHECKING:
    from app.models.gym import Gym
    from app.models.member import Member
    from app.models.subscription import MemberSubscription


def _in(values: type[StrEnum]) -> str:
    return ", ".join(f"'{v.value}'" for v in values)


class PaymentMethod(StrEnum):
    CASH = "cash"
    BANK_TRANSFER = "bank_transfer"
    ESEWA = "esewa"
    KHALTI = "khalti"
    OTHER = "other"  # gym-configured label, e.g. "Card terminal", "Fonepay QR"


ONLINE_METHODS = frozenset({PaymentMethod.ESEWA, PaymentMethod.KHALTI})


class PaymentStatus(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"
    PARTIALLY_REFUNDED = "partially_refunded"


# Statuses whose money was actually received (refunds are subtracted separately).
COLLECTED_STATUSES = frozenset(
    {PaymentStatus.COMPLETED, PaymentStatus.REFUNDED, PaymentStatus.PARTIALLY_REFUNDED}
)


class InvoiceStatus(StrEnum):
    """Stored lifecycle; "overdue" is derived (issued/partially paid past the due date)."""

    DRAFT = "draft"
    ISSUED = "issued"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    CANCELLED = "cancelled"
    OVERDUE = "overdue"  # never stored


class BillingSettings(Base):
    """Per-gym invoice, tax, payment-method and reminder configuration.

    Tax treatment is entirely gym-configured (rate 0 by default): GymNexus does not assume any
    jurisdiction's tax rules.
    """

    __tablename__ = "gym_billing_settings"
    __table_args__ = (
        CheckConstraint("tax_rate >= 0 AND tax_rate <= 100", name="tax_rate_range"),
        CheckConstraint("invoice_due_days BETWEEN 0 AND 365", name="due_days_range"),
        CheckConstraint("expiry_reminder_days BETWEEN 1 AND 60", name="expiry_days_range"),
        CheckConstraint("due_reminder_days BETWEEN 1 AND 60", name="due_days_reminder_range"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gyms.id", ondelete="CASCADE"), primary_key=True
    )
    business_name: Mapped[str | None] = mapped_column(String(150))
    business_address: Mapped[str | None] = mapped_column(String(300))
    tax_id_label: Mapped[str] = mapped_column(String(30), default="Tax ID", server_default="Tax ID")
    tax_id: Mapped[str | None] = mapped_column(String(50))
    tax_label: Mapped[str] = mapped_column(String(30), default="Tax", server_default="Tax")
    tax_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), default=Decimal("0.00"), server_default=text("0")
    )
    invoice_prefix: Mapped[str] = mapped_column(String(12), default="INV-", server_default="INV-")
    receipt_prefix: Mapped[str] = mapped_column(String(12), default="RCPT-", server_default="RCPT-")
    invoice_due_days: Mapped[int] = mapped_column(default=7, server_default=text("7"))
    invoice_footer: Mapped[str | None] = mapped_column(String(500))
    bank_details: Mapped[str | None] = mapped_column(String(500))
    invoice_seq: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    receipt_seq: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    enabled_methods: Mapped[list[str]] = mapped_column(
        JSONB,
        default=lambda: ["cash", "bank_transfer"],
        server_default=text('\'["cash", "bank_transfer"]\'::jsonb'),
    )
    other_method_labels: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    reminders_enabled: Mapped[bool] = mapped_column(default=True, server_default=true())
    email_reminders_enabled: Mapped[bool] = mapped_column(default=False, server_default=false())
    expiry_reminder_days: Mapped[int] = mapped_column(default=7, server_default=text("7"))
    due_reminder_days: Mapped[int] = mapped_column(default=3, server_default=text("3"))
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    gym: Mapped[Gym] = relationship(lazy="raise")


class Invoice(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable snapshot of what was billed. Member, gym and plan details are copied in, so
    later profile or plan edits never change an issued invoice."""

    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("gym_id", "invoice_number"),
        Index("ix_invoices_gym_id_status_due_date", "gym_id", "status", "due_date"),
        Index("ix_invoices_gym_id_member_id", "gym_id", "member_id"),
        Index(
            "uq_invoices_subscription_id_active",
            "subscription_id",
            unique=True,
            postgresql_where=text("status <> 'cancelled'"),
        ),
        CheckConstraint(
            "status IN ('draft', 'issued', 'partially_paid', 'paid', 'cancelled')",
            name="status_valid",
        ),
        CheckConstraint("subtotal >= 0 AND discount_total >= 0", name="amounts_non_negative"),
        CheckConstraint("taxable_amount = subtotal - discount_total", name="taxable_consistent"),
        CheckConstraint("total = taxable_amount + tax_amount", name="total_consistent"),
        CheckConstraint("amount_paid >= 0 AND amount_paid <= total", name="paid_within_total"),
        CheckConstraint("due_date >= issue_date", name="due_after_issue"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id", ondelete="RESTRICT"))
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("member_subscriptions.id", ondelete="RESTRICT")
    )
    invoice_number: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20))
    issue_date: Mapped[date]
    due_date: Mapped[date]
    currency: Mapped[str] = mapped_column(String(3))
    subtotal: Mapped[Decimal] = mapped_column(MONEY)
    discount_total: Mapped[Decimal] = mapped_column(MONEY)
    taxable_amount: Mapped[Decimal] = mapped_column(MONEY)
    tax_label: Mapped[str] = mapped_column(String(30))
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    tax_amount: Mapped[Decimal] = mapped_column(MONEY)
    total: Mapped[Decimal] = mapped_column(MONEY)
    # Net of refunds; maintained in the same transaction as every payment/refund change.
    amount_paid: Mapped[Decimal] = mapped_column(
        MONEY, default=Decimal("0.00"), server_default=text("0")
    )
    # Snapshots
    member_name: Mapped[str] = mapped_column(String(120))
    member_code: Mapped[str] = mapped_column(String(20))
    member_email: Mapped[str | None] = mapped_column(String(320))
    member_phone: Mapped[str | None] = mapped_column(String(32))
    business_name: Mapped[str] = mapped_column(String(150))
    business_address: Mapped[str | None] = mapped_column(String(300))
    tax_id_label: Mapped[str] = mapped_column(String(30))
    tax_id: Mapped[str | None] = mapped_column(String(50))
    footer: Mapped[str | None] = mapped_column(String(500))
    notes: Mapped[str | None] = mapped_column(String(500))
    cancelled_at: Mapped[datetime | None]
    cancelled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    cancellation_reason: Mapped[str | None] = mapped_column(String(300))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    member: Mapped[Member] = relationship(lazy="raise")
    subscription: Mapped[MemberSubscription | None] = relationship(lazy="raise")

    @property
    def balance_due(self) -> Decimal:
        return self.total - self.amount_paid

    def effective_status(self, today: date) -> InvoiceStatus:
        status = InvoiceStatus(self.status)
        if status in (InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID) and self.due_date < today:
            return InvoiceStatus.OVERDUE
        return status


class InvoiceItem(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "invoice_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price >= 0 AND discount >= 0", name="amounts_non_negative"),
        CheckConstraint(
            "line_total = unit_price * quantity - discount", name="line_total_consistent"
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), index=True
    )
    description: Mapped[str] = mapped_column(String(300))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    unit_price: Mapped[Decimal] = mapped_column(MONEY)
    discount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0.00"))
    line_total: Mapped[Decimal] = mapped_column(MONEY)
    period_start: Mapped[date | None]
    period_end: Mapped[date | None]
    position: Mapped[int] = mapped_column(default=1)

    invoice: Mapped[Invoice] = relationship(lazy="raise")


class Payment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Money received (or expected) against an invoice. Never deleted; terminal statuses and
    refund records keep the full history."""

    __tablename__ = "payments"
    __table_args__ = (
        Index("ix_payments_gym_id_status_paid_at", "gym_id", "status", "paid_at"),
        Index("ix_payments_gym_id_member_id", "gym_id", "member_id"),
        Index("ix_payments_gym_id_created_at", "gym_id", "created_at"),
        Index("ix_payments_invoice_id", "invoice_id"),
        # Idempotency: one payment per client-supplied key per gym.
        Index(
            "uq_payments_gym_id_idempotency_key",
            "gym_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "uq_payments_gym_id_receipt_number",
            "gym_id",
            "receipt_number",
            unique=True,
            postgresql_where=text("receipt_number IS NOT NULL"),
        ),
        # A bank reference can back only one live payment in a gym (references are stored
        # normalised to upper case without spaces). Rejected/cancelled entries free it.
        Index(
            "uq_payments_gym_id_bank_reference",
            "gym_id",
            "reference",
            unique=True,
            postgresql_where=text(
                "method = 'bank_transfer' AND status IN "
                "('pending', 'completed', 'refunded', 'partially_refunded')"
            ),
        ),
        # Provider references (eSewa transaction_uuid, Khalti pidx) are unique per provider.
        Index(
            "uq_payments_method_provider_reference",
            "method",
            "provider_reference",
            unique=True,
            postgresql_where=text("provider_reference IS NOT NULL"),
        ),
        CheckConstraint(f"method IN ({_in(PaymentMethod)})", name="method_valid"),
        CheckConstraint(f"status IN ({_in(PaymentStatus)})", name="status_valid"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "refunded_amount >= 0 AND refunded_amount <= amount", name="refund_within_amount"
        ),
        CheckConstraint(
            "method <> 'bank_transfer' OR reference IS NOT NULL", name="bank_transfer_reference"
        ),
        CheckConstraint("method <> 'other' OR method_label IS NOT NULL", name="other_has_label"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id", ondelete="RESTRICT"))
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="RESTRICT"))
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("member_subscriptions.id", ondelete="RESTRICT")
    )
    method: Mapped[str] = mapped_column(String(20))
    method_label: Mapped[str | None] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    refunded_amount: Mapped[Decimal] = mapped_column(
        MONEY, default=Decimal("0.00"), server_default=text("0")
    )
    currency: Mapped[str] = mapped_column(String(3))
    reference: Mapped[str | None] = mapped_column(String(100))
    provider_reference: Mapped[str | None] = mapped_column(String(100))
    provider_transaction_id: Mapped[str | None] = mapped_column(String(100))
    receipt_number: Mapped[str | None] = mapped_column(String(30))
    paid_at: Mapped[datetime | None]
    idempotency_key: Mapped[str | None] = mapped_column(String(100))
    notes: Mapped[str | None] = mapped_column(String(500))
    failure_reason: Mapped[str | None] = mapped_column(String(300))
    has_proof: Mapped[bool] = mapped_column(default=False, server_default=false())
    recorded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    verified_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    verified_at: Mapped[datetime | None]

    member: Mapped[Member] = relationship(lazy="raise")
    invoice: Mapped[Invoice] = relationship(lazy="raise")

    @property
    def net_amount(self) -> Decimal:
        return self.amount - self.refunded_amount


class PaymentProof(Base):
    """Optional proof of a bank transfer (image or PDF), validated by content sniffing."""

    __tablename__ = "payment_proofs"
    __table_args__ = (
        CheckConstraint(
            "content_type IN ('image/jpeg', 'image/png', 'image/webp', 'application/pdf')",
            name="content_type_valid",
        ),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    payment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("payments.id", ondelete="RESTRICT"), primary_key=True
    )
    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"), index=True)
    content_type: Mapped[str] = mapped_column(String(30))
    size_bytes: Mapped[int]
    data: Mapped[bytes] = mapped_column(LargeBinary)
    uploaded_at: Mapped[datetime] = mapped_column(default=utcnow)

    payment: Mapped[Payment] = relationship(lazy="raise")


class PaymentRefund(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "payment_refunds"
    __table_args__ = (
        Index("ix_payment_refunds_gym_id_refunded_at", "gym_id", "refunded_at"),
        CheckConstraint("amount > 0", name="amount_positive"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    payment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("payments.id", ondelete="RESTRICT"), index=True
    )
    amount: Mapped[Decimal] = mapped_column(MONEY)
    reason: Mapped[str] = mapped_column(String(300))
    reference: Mapped[str | None] = mapped_column(String(100))
    refunded_at: Mapped[datetime] = mapped_column(default=utcnow)
    refunded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

    payment: Mapped[Payment] = relationship(lazy="raise")


class GatewayEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only log of every gateway interaction (initiate, return/callback, status check)
    with the verification outcome. Secrets and personal data are never stored here."""

    __tablename__ = "payment_gateway_events"
    __table_args__ = (Index("ix_payment_gateway_events_payment_id", "payment_id"),)

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    payment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("payments.id", ondelete="RESTRICT"))
    provider: Mapped[str] = mapped_column(String(20))
    event_type: Mapped[str] = mapped_column(String(30))
    outcome: Mapped[str] = mapped_column(String(30))
    provider_status: Mapped[str | None] = mapped_column(String(40))
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    occurred_at: Mapped[datetime] = mapped_column(default=utcnow)

    payment: Mapped[Payment] = relationship(lazy="raise")
