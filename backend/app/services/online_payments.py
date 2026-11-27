"""Online payments: checkout, return handling, verification and reconciliation.

Nothing a browser sends can complete a payment. Return URLs only tell us *which* payment to
verify; completion happens solely when the provider's server-side API (eSewa status check,
Khalti lookup) reports success for the exact expected amount. Processing is idempotent:
the payment row is locked and only a pending payment can change state, so repeated or
delayed callbacks (and concurrent reconciliation) cannot double-count money.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.context import RequestMeta
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.money import ZERO, q2
from app.db.base import utcnow
from app.db.session import set_rls_context
from app.models import (
    AuditAction,
    GatewayEvent,
    Gym,
    Invoice,
    InvoiceStatus,
    Member,
    Payment,
    PaymentMethod,
    PaymentRecordStatus,
)
from app.services import billing, invoicing
from app.services.audit import record_audit_event
from app.services.gateways.base import (
    Checkout,
    CheckoutRequest,
    GatewayError,
    PaymentGateway,
    Verification,
    VerificationState,
)
from app.services.gateways.esewa import EsewaGateway, InvalidEsewaPayload
from app.services.payments import ensure_payable
from app.services.tenancy import GymContext


class GatewayUnavailableError(AppError):
    status_code = 502
    code = "gateway_unavailable"
    default_message = "The payment provider could not be reached. Please try again."


class GatewayDisabledError(AppError):
    status_code = 409
    code = "gateway_disabled"


def _gateway(gateways: dict[str, PaymentGateway], provider: str) -> PaymentGateway:
    gateway = gateways.get(provider)
    if gateway is None or not gateway.configured:
        raise GatewayDisabledError(
            f"{provider} is not configured on this server. Ask the platform administrator to "
            "set its merchant credentials.",
        )
    return gateway


def _log_event(
    db: AsyncSession,
    payment: Payment,
    event_type: str,
    outcome: str,
    provider_status: str | None,
    details: dict[str, Any],
) -> None:
    db.add(
        GatewayEvent(
            id=uuid.uuid4(),
            gym_id=payment.gym_id,
            payment_id=payment.id,
            provider=payment.method,
            event_type=event_type,
            outcome=outcome,
            provider_status=provider_status,
            details=details,
            occurred_at=utcnow(),
        )
    )


@dataclass(frozen=True, slots=True)
class StartedCheckout:
    payment: Payment
    checkout: Checkout


async def start_online_payment(
    db: AsyncSession,
    *,
    ctx: GymContext,
    invoice_id: uuid.UUID,
    provider: PaymentMethod,
    amount: Decimal | None,
    idempotency_key: str | None,
    settings: Settings,
    gateways: dict[str, PaymentGateway],
    meta: RequestMeta,
) -> StartedCheckout:
    gateway = _gateway(gateways, provider.value)
    billing_settings = await billing.get_settings(db, ctx.gym.id)
    if provider.value not in billing_settings.enabled_methods:
        raise GatewayDisabledError(f"{provider.value} payments are disabled for this gym.")
    invoice = await invoicing.get_invoice(db, ctx=ctx, invoice_id=invoice_id, for_update=True)
    outstanding = (
        invoice.total - invoice.amount_paid - await invoicing.pending_total(db, invoice.id)
    )
    pay_amount = q2(amount) if amount is not None else outstanding
    await ensure_payable(db, invoice, pay_amount)
    member = await db.get(Member, invoice.member_id)
    assert member is not None  # noqa: S101

    payment = Payment(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        member_id=invoice.member_id,
        invoice_id=invoice.id,
        subscription_id=invoice.subscription_id,
        method=provider.value,
        status=PaymentRecordStatus.PENDING.value,
        amount=pay_amount,
        refunded_amount=ZERO,
        currency=invoice.currency,
        idempotency_key=idempotency_key,
        recorded_by_user_id=ctx.user.id,
    )
    db.add(payment)
    await db.flush()
    callback = f"{settings.public_api_url}{settings.api_v1_prefix}/payments/{provider.value}/return"
    request = CheckoutRequest(
        payment_id=str(payment.id),
        amount=pay_amount,
        order_name=f"{invoice.invoice_number} {ctx.gym.name}",
        return_url=callback,
        failure_url=f"{callback}?ref={payment.id}&result=failure",
        website_url=settings.web_app_url,
        customer_name=member.full_name,
        customer_email=member.email,
        customer_phone=member.phone,
    )
    try:
        checkout, provider_reference = await gateway.start_checkout(request)
    except GatewayError as exc:
        payment.status = PaymentRecordStatus.FAILED.value
        payment.failure_reason = str(exc)[:300]
        _log_event(db, payment, "initiate", "error", None, {"error": str(exc)[:300]})
        await db.commit()
        raise GatewayUnavailableError(str(exc)) from exc
    payment.provider_reference = provider_reference
    _log_event(db, payment, "initiate", "ok", None, {"environment": gateway.environment})
    record_audit_event(
        db,
        action=AuditAction.ONLINE_PAYMENT_INITIATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="payment",
        target_id=payment.id,
        details={
            "provider": provider.value,
            "amount": str(pay_amount),
            "invoice_number": invoice.invoice_number,
        },
    )
    await db.commit()
    return StartedCheckout(payment=payment, checkout=checkout)


async def _lock_invoice(db: AsyncSession, payment: Payment) -> Invoice:
    invoice = await db.scalar(
        select(Invoice).where(Invoice.id == payment.invoice_id).with_for_update()
    )
    assert invoice is not None  # noqa: S101
    return invoice


async def _complete(
    db: AsyncSession,
    payment: Payment,
    invoice: Invoice,
    verification: Verification,
    event_type: str,
    outcome: str,
) -> str:
    payment.status = PaymentRecordStatus.COMPLETED.value
    payment.paid_at = utcnow()
    payment.provider_transaction_id = verification.provider_transaction_id
    payment.receipt_number = await billing.next_number(db, payment.gym_id, "receipt")
    payment.failure_reason = None
    await invoicing.apply_paid_delta(db, invoice, payment.amount)
    _log_event(db, payment, event_type, outcome, verification.provider_status, verification.details)
    record_audit_event(
        db,
        action=AuditAction.PAYMENT_COMPLETED,
        gym_id=payment.gym_id,
        target_type="payment",
        target_id=payment.id,
        details={
            "provider": payment.method,
            "provider_transaction_id": verification.provider_transaction_id,
            "amount": str(payment.amount),
            "receipt_number": payment.receipt_number,
            "late": outcome != "completed",
        },
    )
    return outcome


async def _late_completion(
    db: AsyncSession, payment: Payment, verification: Verification, event_type: str
) -> str:
    """The provider now reports success for a payment we had marked failed (the payer finished
    after the checkout was given up on). The money was taken, so it must not be lost: record it
    if the invoice can still accept it, otherwise flag it for a refund at the provider."""
    invoice = await _lock_invoice(db, payment)
    room = invoice.total - invoice.amount_paid - await invoicing.pending_total(db, invoice.id)
    acceptable = (
        verification.amount is not None
        and verification.amount == payment.amount
        and invoice.status in (InvoiceStatus.ISSUED.value, InvoiceStatus.PARTIALLY_PAID.value)
        and payment.amount <= room
    )
    if acceptable:
        return await _complete(db, payment, invoice, verification, event_type, "completed_late")
    payment.failure_reason = (
        "Provider reported a completed payment (transaction "
        f"{verification.provider_transaction_id or 'unknown'}, amount {verification.amount}) "
        "after it was marked failed, and the invoice cannot accept it. "
        "Refund the payer from the provider dashboard."
    )
    _log_event(
        db,
        payment,
        event_type,
        "late_completion_review",
        verification.provider_status,
        verification.details,
    )
    return "late_completion_review"


async def _apply(
    db: AsyncSession,
    payment: Payment,
    verification: Verification,
    event_type: str,
    abandon_after: timedelta,
) -> str:
    """Move a pending payment to its verified state. Returns an outcome label."""
    if (
        payment.status == PaymentRecordStatus.FAILED.value
        and verification.state is VerificationState.COMPLETED
    ):
        return await _late_completion(db, payment, verification, event_type)
    if payment.status != PaymentRecordStatus.PENDING.value:
        _log_event(
            db,
            payment,
            event_type,
            "already_final",
            verification.provider_status,
            verification.details,
        )
        return "already_final"
    if verification.state is VerificationState.COMPLETED:
        if verification.amount is None or verification.amount != payment.amount:
            # Never complete on a mismatch; keep it pending for staff review.
            payment.failure_reason = (
                f"Amount mismatch: provider reported {verification.amount}, "
                f"expected {payment.amount}. Review required."
            )
            _log_event(
                db,
                payment,
                event_type,
                "amount_mismatch",
                verification.provider_status,
                verification.details,
            )
            return "amount_mismatch"
        invoice = await _lock_invoice(db, payment)
        return await _complete(db, payment, invoice, verification, event_type, "completed")
    if verification.state is VerificationState.NOT_FOUND and (
        utcnow() - payment.created_at < abandon_after
    ):
        # The payer may still be on the provider's page; decide later (reconciliation).
        _log_event(
            db, payment, event_type, "pending", verification.provider_status, verification.details
        )
        return "pending"
    if verification.state in (
        VerificationState.FAILED,
        VerificationState.NOT_FOUND,
        VerificationState.REFUNDED,
    ):
        payment.status = PaymentRecordStatus.FAILED.value
        payment.failure_reason = f"Provider status: {verification.provider_status}"
        _log_event(
            db, payment, event_type, "failed", verification.provider_status, verification.details
        )
        record_audit_event(
            db,
            action=AuditAction.PAYMENT_FAILED,
            gym_id=payment.gym_id,
            target_type="payment",
            target_id=payment.id,
            details={"provider": payment.method, "provider_status": verification.provider_status},
        )
        return "failed"
    _log_event(
        db, payment, event_type, "pending", verification.provider_status, verification.details
    )
    return "pending"


async def verify_payment(
    db: AsyncSession, *, payment: Payment, gateways: dict[str, PaymentGateway], event_type: str
) -> str:
    """Ask the provider and apply the answer. Caller holds the payment row lock."""
    gateway = _gateway(gateways, payment.method)
    if not payment.provider_reference:
        return "not_started"
    try:
        verification = await gateway.verify(
            provider_reference=payment.provider_reference, amount=payment.amount
        )
    except GatewayError as exc:
        _log_event(db, payment, event_type, "provider_unreachable", None, {"error": str(exc)[:300]})
        return "provider_unreachable"
    return await _apply(db, payment, verification, event_type, gateway.abandon_after)


async def _locate(
    db: AsyncSession, method: PaymentMethod, provider_reference: str
) -> Payment | None:
    """Find a payment from an unauthenticated return URL. RLS reveals only the row whose
    provider reference was presented; the tenant context is then taken from that row."""
    await set_rls_context(db, gateway_reference=provider_reference)
    payment = await db.scalar(
        select(Payment).where(
            Payment.method == method.value, Payment.provider_reference == provider_reference
        )
    )
    if payment is None:
        return None
    await set_rls_context(db, gym_id=payment.gym_id, gateway_reference=None)
    return await db.scalar(
        select(Payment)
        .where(Payment.id == payment.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


@dataclass(frozen=True, slots=True)
class ReturnResult:
    payment_id: uuid.UUID | None
    outcome: str


async def handle_esewa_return(
    db: AsyncSession, *, data: str | None, ref: str | None, gateways: dict[str, PaymentGateway]
) -> ReturnResult:
    gateway = gateways.get("esewa")
    if not isinstance(gateway, EsewaGateway) or not gateway.configured:
        return ReturnResult(None, "not_configured")
    reference: str | None = None
    signature_ok = None
    if data:
        try:
            payload = gateway.decode_return_payload(data)
            reference = str(payload.get("transaction_uuid") or "") or None
            signature_ok = True
        except InvalidEsewaPayload as exc:
            signature_ok = False
            reference = exc.claimed_reference  # audit only; never changes state
    if reference is None and ref:
        reference = ref  # failure redirect carries our own reference only
    if not reference:
        return ReturnResult(None, "invalid_callback")
    try:
        reference = str(uuid.UUID(reference))
    except ValueError:
        return ReturnResult(None, "invalid_callback")
    payment = await _locate(db, PaymentMethod.ESEWA, reference)
    if payment is None:
        return ReturnResult(None, "unknown_payment")
    if signature_ok is False:
        # A forged or tampered payload is logged and ignored; it never changes state.
        _log_event(db, payment, "return", "invalid_signature", None, {})
        await db.commit()
        return ReturnResult(payment.id, "invalid_signature")
    outcome = await verify_payment(db, payment=payment, gateways=gateways, event_type="return")
    await db.commit()
    return ReturnResult(payment.id, outcome)


async def handle_khalti_return(
    db: AsyncSession, *, pidx: str | None, gateways: dict[str, PaymentGateway]
) -> ReturnResult:
    if not pidx or len(pidx) > 100:
        return ReturnResult(None, "invalid_callback")
    gateway = gateways.get("khalti")
    if gateway is None or not gateway.configured:
        return ReturnResult(None, "not_configured")
    payment = await _locate(db, PaymentMethod.KHALTI, pidx)
    if payment is None:
        return ReturnResult(None, "unknown_payment")
    # Query parameters (status, amount, transaction_id) are ignored: only lookup decides.
    outcome = await verify_payment(db, payment=payment, gateways=gateways, event_type="return")
    await db.commit()
    return ReturnResult(payment.id, outcome)


async def verify_by_staff(
    db: AsyncSession, *, ctx: GymContext, payment_id: uuid.UUID, gateways: dict[str, PaymentGateway]
) -> tuple[Payment, str]:
    payment = await db.scalar(
        select(Payment)
        .where(Payment.id == payment_id, Payment.gym_id == ctx.gym.id)
        .with_for_update()
    )
    if payment is None:
        raise NotFoundError("Payment not found.", code="payment_not_found")
    if payment.method not in (PaymentMethod.ESEWA.value, PaymentMethod.KHALTI.value):
        raise ConflictError(
            "Only online payments are verified with a provider.", code="not_online_payment"
        )
    outcome = await verify_payment(
        db, payment=payment, gateways=gateways, event_type="manual_check"
    )
    await db.commit()
    return payment, outcome


async def reconcile_gym(
    db: AsyncSession, *, gym: Gym, gateways: dict[str, PaymentGateway]
) -> dict[str, int]:
    """Re-verify online payments left pending (closed browser, delayed redirect). Only the
    provider's answer changes their state; a payment still pending at the provider stays
    pending (Khalti: "hold the transaction")."""
    cutoff = utcnow() - timedelta(minutes=2)
    rows = list(
        await db.scalars(
            select(Payment)
            .where(
                Payment.gym_id == gym.id,
                Payment.status == PaymentRecordStatus.PENDING.value,
                Payment.method.in_([PaymentMethod.ESEWA.value, PaymentMethod.KHALTI.value]),
                Payment.provider_reference.is_not(None),
                Payment.created_at < cutoff,
            )
            .with_for_update(skip_locked=True)
            .limit(100)
        )
    )
    counts: dict[str, int] = {}
    for payment in rows:
        gateway = gateways.get(payment.method)
        if gateway is None or not gateway.configured:
            continue
        outcome = await verify_payment(
            db, payment=payment, gateways=gateways, event_type="reconcile"
        )
        counts[outcome] = counts.get(outcome, 0) + 1
    await db.commit()
    return counts
