"""Recording, verifying and refunding payments.

Rules
-----
* Every payment belongs to an invoice. The invoice row is locked (FOR UPDATE) while money is
  added, so concurrent requests can never overpay it.
* Overpayment is prevented: completed + pending payments may not exceed the invoice total
  (no credit balances are kept).
* Cash and gym-defined "other" methods are completed immediately and get a receipt number.
* Bank transfers stay pending until a user with payments:verify approves (or rejects) them.
  A bank reference can back only one live payment per gym.
* Online payments (eSewa, Khalti) are completed only by server-side provider verification
  (see app.services.online_payments).
* Nothing is deleted: payments end in a terminal status and refunds are separate records.
* Idempotency: a client-supplied key returns the original payment instead of a duplicate.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.core.money import ZERO, format_amount, q2
from app.db.base import utcnow
from app.db.errors import violates_constraint
from app.models import (
    AuditAction,
    Invoice,
    InvoiceStatus,
    Member,
    Payment,
    PaymentMethod,
    PaymentProof,
    PaymentRecordStatus,
    PaymentRefund,
)
from app.services import billing, invoicing
from app.services.audit import record_audit_event
from app.services.members import detect_image_type
from app.services.tenancy import GymContext

MAX_PROOF_BYTES = 5 * 1024 * 1024
OFFLINE_METHODS = frozenset({PaymentMethod.CASH, PaymentMethod.BANK_TRANSFER, PaymentMethod.OTHER})


def normalize_reference(reference: str) -> str:
    """Bank references compared case- and whitespace-insensitively."""
    return re.sub(r"\s+", "", reference).upper()


def detect_proof_type(data: bytes) -> str | None:
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    return detect_image_type(data)


@dataclass(frozen=True, slots=True)
class RecordPayment:
    method: PaymentMethod
    amount: Decimal
    method_label: str | None = None
    reference: str | None = None
    notes: str | None = None
    paid_on: date | None = None
    idempotency_key: str | None = None


class OverpaymentError(UnprocessableError):
    code = "overpayment"


def _amount_error(message: str, code: str = "invalid_amount") -> UnprocessableError:
    return UnprocessableError(
        message, code=code, details=[{"field": "amount", "message": message, "type": "value_error"}]
    )


async def get_payment(
    db: AsyncSession, *, ctx: GymContext, payment_id: uuid.UUID, for_update: bool = False
) -> Payment:
    stmt = select(Payment).where(Payment.id == payment_id, Payment.gym_id == ctx.gym.id)
    if for_update:
        stmt = stmt.with_for_update()
    payment = await db.scalar(stmt)
    if payment is None:
        raise NotFoundError("Payment not found.", code="payment_not_found")
    return payment


async def _existing_for_key(db: AsyncSession, ctx: GymContext, key: str) -> Payment | None:
    return await db.scalar(
        select(Payment).where(Payment.gym_id == ctx.gym.id, Payment.idempotency_key == key)
    )


def _idempotent_replay(existing: Payment, invoice_id: uuid.UUID, amount: Decimal) -> Payment:
    if existing.invoice_id != invoice_id or existing.amount != q2(amount):
        raise ConflictError(
            "This idempotency key was already used for a different payment.",
            code="idempotency_key_reused",
        )
    return existing


async def ensure_payable(db: AsyncSession, invoice: Invoice, amount: Decimal) -> None:
    """Reject non-positive amounts and anything beyond what is still owed (minus pending)."""
    if invoice.status == InvoiceStatus.CANCELLED.value:
        raise ConflictError("This invoice is cancelled.", code="invoice_cancelled")
    if invoice.status == InvoiceStatus.DRAFT.value:
        raise ConflictError("Issue the invoice before taking payments.", code="invoice_draft")
    if amount <= ZERO:
        raise _amount_error("The amount must be greater than zero.")
    available = invoice.total - invoice.amount_paid - await invoicing.pending_total(db, invoice.id)
    if amount > available:
        raise OverpaymentError(
            f"The amount exceeds the outstanding balance ({invoice.currency} "
            f"{format_amount(max(available, ZERO))}, "
            "after pending payments). Overpayments and credit balances are not supported.",
            details=[
                {
                    "field": "amount",
                    "message": "Exceeds the outstanding balance.",
                    "type": "value_error",
                }
            ],
        )


def _paid_at(ctx: GymContext, paid_on: date | None) -> datetime:
    if paid_on is None:
        return utcnow()
    zone = ZoneInfo(ctx.gym.timezone)
    today = datetime.now(zone).date()
    if paid_on > today or paid_on < today - timedelta(days=366):
        raise UnprocessableError(
            "The payment date must be within the last year and not in the future.",
            code="invalid_payment_date",
            details=[{"field": "paid_on", "message": "Out of range.", "type": "value_error"}],
        )
    if paid_on == today:
        return utcnow()
    return datetime(paid_on.year, paid_on.month, paid_on.day, 12, tzinfo=zone)


async def _complete(
    db: AsyncSession, ctx: GymContext, payment: Payment, invoice: Invoice, paid_at: datetime
) -> None:
    payment.status = PaymentRecordStatus.COMPLETED.value
    payment.paid_at = paid_at
    payment.receipt_number = await billing.next_number(db, ctx.gym.id, "receipt")
    await invoicing.apply_paid_delta(db, invoice, payment.amount)


async def record_payment(
    db: AsyncSession,
    *,
    ctx: GymContext,
    invoice_id: uuid.UUID,
    data: RecordPayment,
    meta: RequestMeta,
) -> tuple[Payment, bool]:
    """Record an offline payment. Returns (payment, created); created is False on an
    idempotent replay."""
    if data.idempotency_key and (
        existing := await _existing_for_key(db, ctx, data.idempotency_key)
    ):
        return _idempotent_replay(existing, invoice_id, data.amount), False
    if data.method not in OFFLINE_METHODS:
        raise UnprocessableError(
            "Online payments are started with the online checkout endpoint.", code="invalid_method"
        )
    settings = await billing.get_settings(db, ctx.gym.id)
    if data.method.value not in settings.enabled_methods:
        raise ConflictError(
            f"The {data.method.value} payment method is disabled for this gym.",
            code="method_disabled",
        )
    label = None
    if data.method is PaymentMethod.OTHER:
        if not data.method_label or data.method_label not in settings.other_method_labels:
            raise UnprocessableError(
                "Choose one of the gym's configured payment methods.",
                code="invalid_method_label",
                details=[
                    {
                        "field": "method_label",
                        "message": "Not a configured method.",
                        "type": "value_error",
                    }
                ],
            )
        label = data.method_label
    reference = normalize_reference(data.reference) if data.reference else None
    if data.method is PaymentMethod.BANK_TRANSFER and not reference:
        raise UnprocessableError(
            "A bank transfer needs the bank's transaction reference.",
            code="reference_required",
            details=[
                {
                    "field": "reference",
                    "message": "Required for bank transfers.",
                    "type": "value_error",
                }
            ],
        )
    reference_taken = ConflictError(
        "This bank reference is already used by another payment in this gym.",
        code="duplicate_reference",
    )
    if data.method is PaymentMethod.BANK_TRANSFER and await db.scalar(
        select(Payment.id).where(
            Payment.gym_id == ctx.gym.id,
            Payment.method == PaymentMethod.BANK_TRANSFER.value,
            Payment.reference == reference,
            Payment.status.in_(["pending", "completed", "refunded", "partially_refunded"]),
        )
    ):
        raise reference_taken

    invoice = await invoicing.get_invoice(db, ctx=ctx, invoice_id=invoice_id, for_update=True)
    amount = q2(data.amount)
    await ensure_payable(db, invoice, amount)
    paid_at = _paid_at(ctx, data.paid_on)
    payment = Payment(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        member_id=invoice.member_id,
        invoice_id=invoice.id,
        subscription_id=invoice.subscription_id,
        method=data.method.value,
        method_label=label,
        status=PaymentRecordStatus.PENDING.value,
        amount=amount,
        refunded_amount=ZERO,
        currency=invoice.currency,
        reference=reference,
        idempotency_key=data.idempotency_key,
        notes=data.notes,
        recorded_by_user_id=ctx.user.id,
    )
    db.add(payment)
    if data.method is not PaymentMethod.BANK_TRANSFER:
        await _complete(db, ctx, payment, invoice, paid_at)
    else:
        payment.paid_at = None  # set when verified
    record_audit_event(
        db,
        action=AuditAction.PAYMENT_RECORDED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="payment",
        target_id=payment.id,
        details={
            "invoice_number": invoice.invoice_number,
            "method": payment.method,
            "amount": str(amount),
            "currency": payment.currency,
            "status": payment.status,
        },
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if violates_constraint(exc, "uq_payments_gym_id_bank_reference"):
            raise reference_taken from exc
        if data.idempotency_key and violates_constraint(exc, "uq_payments_gym_id_idempotency_key"):
            existing = await _existing_for_key(db, ctx, data.idempotency_key)
            if existing:
                return _idempotent_replay(existing, invoice_id, data.amount), False
        raise
    return payment, True


async def _pending_bank_transfer(
    db: AsyncSession, ctx: GymContext, payment_id: uuid.UUID
) -> Payment:
    payment = await get_payment(db, ctx=ctx, payment_id=payment_id, for_update=True)
    if payment.method != PaymentMethod.BANK_TRANSFER.value:
        raise ConflictError("Only bank transfers are verified this way.", code="not_bank_transfer")
    if payment.status != PaymentRecordStatus.PENDING.value:
        raise ConflictError(
            f"This transfer is already {payment.status}.", code="payment_not_pending"
        )
    return payment


async def approve_bank_transfer(
    db: AsyncSession, *, ctx: GymContext, payment_id: uuid.UUID, meta: RequestMeta
) -> Payment:
    payment = await _pending_bank_transfer(db, ctx, payment_id)
    invoice = await invoicing.get_invoice(
        db, ctx=ctx, invoice_id=payment.invoice_id, for_update=True
    )
    if invoice.status == InvoiceStatus.CANCELLED.value:
        raise ConflictError(
            "The invoice was cancelled; reject this transfer instead.", code="invoice_cancelled"
        )
    await _complete(db, ctx, payment, invoice, utcnow())
    payment.verified_by_user_id = ctx.user.id
    payment.verified_at = utcnow()
    record_audit_event(
        db,
        action=AuditAction.PAYMENT_APPROVED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="payment",
        target_id=payment.id,
        details={
            "reference": payment.reference,
            "amount": str(payment.amount),
            "receipt_number": payment.receipt_number,
        },
    )
    await db.commit()
    return payment


async def reject_bank_transfer(
    db: AsyncSession, *, ctx: GymContext, payment_id: uuid.UUID, reason: str, meta: RequestMeta
) -> Payment:
    payment = await _pending_bank_transfer(db, ctx, payment_id)
    payment.status = PaymentRecordStatus.FAILED.value
    payment.failure_reason = f"Rejected: {reason}"
    payment.verified_by_user_id = ctx.user.id
    payment.verified_at = utcnow()
    record_audit_event(
        db,
        action=AuditAction.PAYMENT_REJECTED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="payment",
        target_id=payment.id,
        details={"reference": payment.reference, "reason": reason},
    )
    await db.commit()
    return payment


async def cancel_pending_payment(
    db: AsyncSession, *, ctx: GymContext, payment_id: uuid.UUID, reason: str, meta: RequestMeta
) -> Payment:
    """Withdraw a pending entry made in error (online checkouts are resolved by verification)."""
    payment = await get_payment(db, ctx=ctx, payment_id=payment_id, for_update=True)
    if payment.status != PaymentRecordStatus.PENDING.value:
        raise ConflictError(
            f"Only pending payments can be cancelled; this one is {payment.status}.",
            code="payment_not_pending",
        )
    if payment.method in (PaymentMethod.ESEWA.value, PaymentMethod.KHALTI.value):
        raise ConflictError(
            "Online payments are settled by the provider; use 'verify' to refresh their status.",
            code="online_payment_pending",
        )
    payment.status = PaymentRecordStatus.CANCELLED.value
    payment.failure_reason = f"Cancelled: {reason}"
    record_audit_event(
        db,
        action=AuditAction.PAYMENT_CANCELLED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="payment",
        target_id=payment.id,
        details={"reason": reason},
    )
    await db.commit()
    return payment


async def refund_payment(
    db: AsyncSession,
    *,
    ctx: GymContext,
    payment_id: uuid.UUID,
    amount: Decimal,
    reason: str,
    reference: str | None,
    meta: RequestMeta,
) -> tuple[Payment, PaymentRefund]:
    """Record money returned to the member. For eSewa/Khalti payments the refund itself must
    be performed in the provider's merchant dashboard; this records it in GymNexus."""
    payment = await get_payment(db, ctx=ctx, payment_id=payment_id, for_update=True)
    if payment.status not in (
        PaymentRecordStatus.COMPLETED.value,
        PaymentRecordStatus.PARTIALLY_REFUNDED.value,
    ):
        raise ConflictError(
            f"Only completed payments can be refunded; this one is {payment.status}.",
            code="payment_not_refundable",
        )
    amount = q2(amount)
    refundable = payment.amount - payment.refunded_amount
    if amount <= ZERO:
        raise _amount_error("The refund amount must be greater than zero.")
    if amount > refundable:
        raise _amount_error(
            f"At most {payment.currency} {format_amount(refundable)} can still be refunded.",
            code="refund_exceeds_payment",
        )
    invoice = await invoicing.get_invoice(
        db, ctx=ctx, invoice_id=payment.invoice_id, for_update=True
    )
    refund = PaymentRefund(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        payment_id=payment.id,
        amount=amount,
        reason=reason,
        reference=reference,
        refunded_at=utcnow(),
        refunded_by_user_id=ctx.user.id,
    )
    db.add(refund)
    payment.refunded_amount = payment.refunded_amount + amount
    payment.status = (
        PaymentRecordStatus.REFUNDED.value
        if payment.refunded_amount == payment.amount
        else PaymentRecordStatus.PARTIALLY_REFUNDED.value
    )
    await invoicing.apply_paid_delta(db, invoice, -amount)
    record_audit_event(
        db,
        action=AuditAction.PAYMENT_REFUNDED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="payment",
        target_id=payment.id,
        details={
            "amount": str(amount),
            "reason": reason,
            "refund_id": str(refund.id),
            "status": payment.status,
        },
    )
    await db.commit()
    return payment, refund


async def upload_proof(
    db: AsyncSession, *, ctx: GymContext, payment_id: uuid.UUID, data: bytes, meta: RequestMeta
) -> Payment:
    if not data:
        raise UnprocessableError("The uploaded file is empty.", code="invalid_proof")
    if len(data) > MAX_PROOF_BYTES:
        raise UnprocessableError("Proof files must be 5 MB or smaller.", code="invalid_proof")
    content_type = detect_proof_type(data)
    if content_type is None:
        raise UnprocessableError("Upload a JPEG, PNG, WebP image or a PDF.", code="invalid_proof")
    payment = await get_payment(db, ctx=ctx, payment_id=payment_id, for_update=True)
    if payment.method != PaymentMethod.BANK_TRANSFER.value:
        raise ConflictError("Proof of payment applies to bank transfers.", code="not_bank_transfer")
    if payment.status != PaymentRecordStatus.PENDING.value:
        raise ConflictError(
            "Proof can only be added while the transfer is pending.", code="payment_not_pending"
        )
    proof = await db.get(PaymentProof, payment.id)
    if proof is None:
        proof = PaymentProof(payment_id=payment.id, gym_id=ctx.gym.id)
        db.add(proof)
    proof.content_type = content_type
    proof.size_bytes = len(data)
    proof.data = data
    proof.uploaded_at = utcnow()
    payment.has_proof = True
    record_audit_event(
        db,
        action=AuditAction.PAYMENT_PROOF_UPLOADED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="payment",
        target_id=payment.id,
        details={"content_type": content_type, "size_bytes": len(data)},
    )
    await db.commit()
    return payment


async def get_proof(db: AsyncSession, *, ctx: GymContext, payment_id: uuid.UUID) -> PaymentProof:
    payment = await get_payment(db, ctx=ctx, payment_id=payment_id)
    proof = await db.get(PaymentProof, payment.id)
    if proof is None:
        raise NotFoundError("No proof was uploaded for this payment.", code="proof_not_found")
    return proof


@dataclass(frozen=True, slots=True)
class PaymentListQuery:
    status: PaymentRecordStatus | None = None
    method: PaymentMethod | None = None
    member_id: uuid.UUID | None = None
    invoice_id: uuid.UUID | None = None
    q: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    limit: int = 50
    offset: int = 0


def date_bounds(
    tz: str, date_from: date | None, date_to: date | None
) -> tuple[datetime | None, datetime | None]:
    """Inclusive local dates -> [start, end) instants in the gym's time zone."""
    zone = ZoneInfo(tz)
    start = (
        datetime(date_from.year, date_from.month, date_from.day, tzinfo=zone) if date_from else None
    )
    end = (
        datetime(date_to.year, date_to.month, date_to.day, tzinfo=zone) + timedelta(days=1)
        if date_to
        else None
    )
    return start, end


async def list_payments(
    db: AsyncSession, *, ctx: GymContext, query: PaymentListQuery
) -> tuple[list[tuple[Payment, Member, Invoice]], int]:
    conditions: list[ColumnElement[bool]] = [Payment.gym_id == ctx.gym.id]
    if query.status is not None:
        conditions.append(Payment.status == query.status.value)
    if query.method is not None:
        conditions.append(Payment.method == query.method.value)
    if query.member_id is not None:
        conditions.append(Payment.member_id == query.member_id)
    if query.invoice_id is not None:
        conditions.append(Payment.invoice_id == query.invoice_id)
    if query.q and query.q.strip():
        term = query.q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{term}%"
        conditions.append(
            or_(
                Member.full_name.ilike(pattern, escape="\\"),
                Member.member_code.ilike(pattern, escape="\\"),
                Payment.reference.ilike(pattern, escape="\\"),
                Payment.receipt_number.ilike(pattern, escape="\\"),
                Payment.provider_transaction_id.ilike(pattern, escape="\\"),
                Invoice.invoice_number.ilike(pattern, escape="\\"),
            )
        )
    start, end = date_bounds(ctx.gym.timezone, query.date_from, query.date_to)
    occurred = func.coalesce(Payment.paid_at, Payment.created_at)
    if start is not None:
        conditions.append(occurred >= start)
    if end is not None:
        conditions.append(occurred < end)
    base = (
        select(Payment, Member, Invoice)
        .join(Member, Member.id == Payment.member_id)
        .join(Invoice, Invoice.id == Payment.invoice_id)
        .where(*conditions)
    )
    total = await db.scalar(select(func.count()).select_from(base.subquery()))
    rows = (
        await db.execute(
            base.order_by(occurred.desc(), Payment.id.desc())
            .limit(query.limit)
            .offset(query.offset)
        )
    ).all()
    return [(p, m, i) for p, m, i in rows], int(total or 0)


async def payment_detail(
    db: AsyncSession, *, ctx: GymContext, payment_id: uuid.UUID
) -> tuple[Payment, Member, Invoice, list[PaymentRefund]]:
    payment = await get_payment(db, ctx=ctx, payment_id=payment_id)
    member = await db.get(Member, payment.member_id)
    invoice = await db.get(Invoice, payment.invoice_id)
    assert member is not None and invoice is not None  # noqa: S101 - RESTRICT foreign keys
    refunds = list(
        await db.scalars(
            select(PaymentRefund)
            .where(PaymentRefund.payment_id == payment.id)
            .order_by(PaymentRefund.refunded_at)
        )
    )
    return payment, member, invoice, refunds
