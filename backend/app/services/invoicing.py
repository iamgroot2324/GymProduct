"""Invoices: issued automatically when a subscription is sold, kept immutable afterwards.

Totals: taxable = subtotal - discount; tax = taxable x gym tax rate (half-up to cents);
total = taxable + tax. `amount_paid` is net of refunds and is updated in the same transaction
as every payment change, together with the stored status and the subscription's
payment_status.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.core.errors import ConflictError, NotFoundError
from app.core.money import ZERO, percent_of, q2
from app.db.base import utcnow
from app.models import (
    AuditAction,
    Invoice,
    InvoiceItem,
    InvoiceStatus,
    Member,
    MemberSubscription,
    Payment,
    PaymentRecordStatus,
    PaymentStatus,
)
from app.services import billing
from app.services.audit import record_audit_event
from app.services.members import gym_today
from app.services.tenancy import GymContext


def _period_text(start: date, end: date) -> str:
    return f"{start.isoformat()} to {end.isoformat()}"


async def create_invoice_for_subscription(
    db: AsyncSession,
    *,
    ctx: GymContext,
    subscription: MemberSubscription,
    member: Member,
    meta: RequestMeta | None,
) -> Invoice:
    """Issue the invoice for a newly sold subscription (called inside the sale transaction)."""
    settings = await billing.get_settings(db, ctx.gym.id)
    today = gym_today(ctx.gym)
    subtotal = q2(subscription.price)
    discount = q2(subscription.discount_amount)
    taxable = subtotal - discount
    tax = percent_of(taxable, settings.tax_rate)
    invoice = Invoice(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        member_id=member.id,
        subscription_id=subscription.id,
        invoice_number=await billing.next_number(db, ctx.gym.id, "invoice"),
        status=InvoiceStatus.PAID.value if taxable + tax == ZERO else InvoiceStatus.ISSUED.value,
        issue_date=today,
        due_date=today + timedelta(days=settings.invoice_due_days),
        currency=subscription.currency,
        subtotal=subtotal,
        discount_total=discount,
        taxable_amount=taxable,
        tax_label=settings.tax_label,
        tax_rate=settings.tax_rate,
        tax_amount=tax,
        total=taxable + tax,
        amount_paid=ZERO,
        member_name=member.full_name,
        member_code=member.member_code,
        member_email=member.email,
        member_phone=member.phone,
        business_name=settings.business_name or ctx.gym.name,
        business_address=settings.business_address,
        tax_id_label=settings.tax_id_label,
        tax_id=settings.tax_id,
        footer=settings.invoice_footer,
        created_by_user_id=ctx.user.id,
    )
    item = InvoiceItem(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        invoice_id=invoice.id,
        description=(
            f"{subscription.plan_name} membership "
            f"({_period_text(subscription.start_date, subscription.end_date)})"
        ),
        quantity=1,
        unit_price=subtotal,
        discount=discount,
        line_total=taxable,
        period_start=subscription.start_date,
        period_end=subscription.end_date,
        position=1,
    )
    db.add_all([invoice, item])
    record_audit_event(
        db,
        action=AuditAction.INVOICE_ISSUED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="invoice",
        target_id=invoice.id,
        details={
            "invoice_number": invoice.invoice_number,
            "total": str(invoice.total),
            "currency": invoice.currency,
        },
    )
    return invoice


def recompute_status(invoice: Invoice) -> None:
    """Stored status from the paid amount (cancelled/draft invoices are left alone)."""
    if invoice.status in (InvoiceStatus.CANCELLED.value, InvoiceStatus.DRAFT.value):
        return
    if invoice.amount_paid >= invoice.total:
        invoice.status = InvoiceStatus.PAID.value
    elif invoice.amount_paid > ZERO:
        invoice.status = InvoiceStatus.PARTIALLY_PAID.value
    else:
        invoice.status = InvoiceStatus.ISSUED.value


async def sync_subscription_payment_status(db: AsyncSession, invoice: Invoice) -> None:
    if invoice.subscription_id is None:
        return
    subscription = await db.get(MemberSubscription, invoice.subscription_id)
    if subscription is None:
        return
    if invoice.amount_paid >= invoice.total:
        subscription.payment_status = PaymentStatus.PAID.value
    elif invoice.amount_paid > ZERO:
        subscription.payment_status = PaymentStatus.PARTIALLY_PAID.value
    else:
        subscription.payment_status = PaymentStatus.UNPAID.value


async def apply_paid_delta(db: AsyncSession, invoice: Invoice, delta: Decimal) -> None:
    """Add (payment completed) or subtract (refund) money from an invoice."""
    invoice.amount_paid = q2(invoice.amount_paid + delta)
    recompute_status(invoice)
    await sync_subscription_payment_status(db, invoice)


async def get_invoice(
    db: AsyncSession, *, ctx: GymContext, invoice_id: uuid.UUID, for_update: bool = False
) -> Invoice:
    stmt = select(Invoice).where(Invoice.id == invoice_id, Invoice.gym_id == ctx.gym.id)
    if for_update:
        stmt = stmt.with_for_update()
    invoice = await db.scalar(stmt)
    if invoice is None:
        raise NotFoundError("Invoice not found.", code="invoice_not_found")
    return invoice


async def invoice_items(db: AsyncSession, invoice: Invoice) -> list[InvoiceItem]:
    rows = await db.scalars(
        select(InvoiceItem)
        .where(InvoiceItem.invoice_id == invoice.id)
        .order_by(InvoiceItem.position)
    )
    return list(rows)


async def pending_total(db: AsyncSession, invoice_id: uuid.UUID) -> Decimal:
    """Money promised by pending payments (bank transfers awaiting verification, online
    checkouts in progress). Reserved so they cannot overpay the invoice."""
    value = await db.scalar(
        select(func.coalesce(func.sum(Payment.amount), 0)).where(
            Payment.invoice_id == invoice_id, Payment.status == PaymentRecordStatus.PENDING.value
        )
    )
    return q2(Decimal(value or 0))


def status_condition(status: InvoiceStatus, today: date) -> ColumnElement[bool]:
    unpaid = Invoice.status.in_([InvoiceStatus.ISSUED.value, InvoiceStatus.PARTIALLY_PAID.value])
    if status is InvoiceStatus.OVERDUE:
        return and_(unpaid, Invoice.due_date < today)
    if status in (InvoiceStatus.ISSUED, InvoiceStatus.PARTIALLY_PAID):
        return and_(Invoice.status == status.value, Invoice.due_date >= today)
    return Invoice.status == status.value


@dataclass(frozen=True, slots=True)
class InvoiceListQuery:
    status: InvoiceStatus | None = None
    member_id: uuid.UUID | None = None
    q: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    outstanding_only: bool = False
    limit: int = 50
    offset: int = 0


async def list_invoices(
    db: AsyncSession, *, ctx: GymContext, query: InvoiceListQuery
) -> tuple[list[Invoice], int]:
    today = gym_today(ctx.gym)
    conditions: list[ColumnElement[bool]] = [Invoice.gym_id == ctx.gym.id]
    if query.status is not None:
        conditions.append(status_condition(query.status, today))
    if query.member_id is not None:
        conditions.append(Invoice.member_id == query.member_id)
    if query.q and query.q.strip():
        term = query.q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{term}%"
        conditions.append(
            or_(
                Invoice.invoice_number.ilike(pattern, escape="\\"),
                Invoice.member_name.ilike(pattern, escape="\\"),
                Invoice.member_code.ilike(pattern, escape="\\"),
            )
        )
    if query.date_from is not None:
        conditions.append(Invoice.issue_date >= query.date_from)
    if query.date_to is not None:
        conditions.append(Invoice.issue_date <= query.date_to)
    if query.outstanding_only:
        conditions.append(
            Invoice.status.in_([InvoiceStatus.ISSUED.value, InvoiceStatus.PARTIALLY_PAID.value])
        )
    total = await db.scalar(select(func.count()).select_from(Invoice).where(*conditions))
    rows = await db.scalars(
        select(Invoice)
        .where(*conditions)
        .order_by(Invoice.issue_date.desc(), Invoice.invoice_number.desc())
        .limit(query.limit)
        .offset(query.offset)
    )
    return list(rows), int(total or 0)


async def update_invoice(
    db: AsyncSession,
    *,
    ctx: GymContext,
    invoice_id: uuid.UUID,
    due_date: date | None,
    notes: str | None,
    notes_set: bool,
    meta: RequestMeta,
) -> Invoice:
    """Adjust administrative fields only; amounts of an issued invoice never change."""
    invoice = await get_invoice(db, ctx=ctx, invoice_id=invoice_id, for_update=True)
    if invoice.status == InvoiceStatus.CANCELLED.value:
        raise ConflictError("A cancelled invoice cannot be changed.", code="invoice_cancelled")
    changes: dict[str, object] = {}
    if due_date is not None and due_date != invoice.due_date:
        if due_date < invoice.issue_date:
            raise ConflictError(
                "The due date cannot be before the issue date.", code="invalid_due_date"
            )
        changes["due_date"] = {"from": invoice.due_date.isoformat(), "to": due_date.isoformat()}
        invoice.due_date = due_date
    if notes_set and notes != invoice.notes:
        changes["notes"] = "changed"
        invoice.notes = notes
    if changes:
        record_audit_event(
            db,
            action=AuditAction.INVOICE_UPDATED,
            meta=meta,
            actor_user_id=ctx.user.id,
            gym_id=ctx.gym.id,
            target_type="invoice",
            target_id=invoice.id,
            details={"invoice_number": invoice.invoice_number, "changes": changes},
        )
        await db.commit()
    return invoice


async def cancel_invoice(
    db: AsyncSession,
    *,
    ctx: GymContext,
    invoice_id: uuid.UUID,
    reason: str,
    meta: RequestMeta | None,
    commit: bool = True,
) -> Invoice:
    """Only invoices with no money held (nothing paid net of refunds, nothing pending)."""
    invoice = await get_invoice(db, ctx=ctx, invoice_id=invoice_id, for_update=True)
    if invoice.status == InvoiceStatus.CANCELLED.value:
        raise ConflictError("The invoice is already cancelled.", code="invoice_cancelled")
    if invoice.amount_paid > ZERO or await pending_total(db, invoice.id) > ZERO:
        raise ConflictError(
            "This invoice has payments. Refund them (or resolve pending payments) "
            "before cancelling.",
            code="invoice_has_payments",
        )
    invoice.status = InvoiceStatus.CANCELLED.value
    invoice.cancelled_at = utcnow()
    invoice.cancelled_by_user_id = ctx.user.id
    invoice.cancellation_reason = reason
    record_audit_event(
        db,
        action=AuditAction.INVOICE_CANCELLED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="invoice",
        target_id=invoice.id,
        details={"invoice_number": invoice.invoice_number, "reason": reason},
    )
    if commit:
        await db.commit()
    return invoice


async def invoice_for_subscription(db: AsyncSession, subscription_id: uuid.UUID) -> Invoice | None:
    return await db.scalar(
        select(Invoice).where(
            Invoice.subscription_id == subscription_id,
            Invoice.status != InvoiceStatus.CANCELLED.value,
        )
    )


async def generate_missing_invoice(
    db: AsyncSession, *, ctx: GymContext, subscription_id: uuid.UUID, meta: RequestMeta
) -> Invoice:
    """For subscriptions sold before invoicing existed (Milestone 2 data)."""
    row = (
        await db.execute(
            select(MemberSubscription, Member)
            .join(Member, Member.id == MemberSubscription.member_id)
            .where(
                MemberSubscription.id == subscription_id, MemberSubscription.gym_id == ctx.gym.id
            )
            .with_for_update(of=MemberSubscription)
        )
    ).first()
    if row is None:
        raise NotFoundError("Subscription not found.", code="subscription_not_found")
    subscription, member = row
    if subscription.cancelled_at is not None:
        raise ConflictError(
            "Cancelled subscriptions are not invoiced.", code="subscription_cancelled"
        )
    if await invoice_for_subscription(db, subscription.id) is not None:
        raise ConflictError("This subscription already has an invoice.", code="invoice_exists")
    invoice = await create_invoice_for_subscription(
        db, ctx=ctx, subscription=subscription, member=member, meta=meta
    )
    await db.commit()
    return invoice
