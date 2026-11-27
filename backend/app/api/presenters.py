"""Convert ORM rows into response schemas (keeps routers thin and output consistent)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from app.core.money import ZERO
from app.core.periods import DurationUnit
from app.core.rbac import GymRole, Permission, permissions_for
from app.models import (
    AuditLog,
    Gender,
    Gym,
    GymMembership,
    GymStatus,
    Invoice,
    InvoiceItem,
    Member,
    MembershipStatus,
    MemberStatus,
    MemberSubscription,
    Payment,
    PaymentMethod,
    PaymentRecordStatus,
    PaymentRefund,
    PaymentStatus,
    StaffInvitation,
    User,
)
from app.schemas.audit import AuditActorOut, AuditLogOut
from app.schemas.auth import TokenResponse, UserOut
from app.schemas.finance import (
    InvoiceItemOut,
    InvoiceOut,
    PaymentDetailOut,
    PaymentMemberOut,
    PaymentOut,
    RefundOut,
)
from app.schemas.gym import GymSummary, MembershipOut
from app.schemas.invitation import InvitationOut, InviterOut
from app.schemas.member import MemberOut, MembershipSummary
from app.schemas.staff import StaffMemberOut, StaffUser
from app.schemas.subscription import SubscriptionMember, SubscriptionOut
from app.services.auth import IssuedTokens
from app.services.tenancy import GymContext


def membership_out(membership: GymMembership, gym: Gym) -> MembershipOut:
    usable = membership.status == MembershipStatus.ACTIVE and gym.status == GymStatus.ACTIVE
    return MembershipOut(
        id=membership.id,
        role=GymRole(membership.role),
        status=MembershipStatus(membership.status),
        permissions=sorted(permissions_for(membership.role)) if usable else [],
        gym=GymSummary.model_validate(gym),
        member_id=membership.member_id,
    )


def token_response(
    user: User, tokens: IssuedTokens, *, now: datetime, include_refresh_token: bool
) -> TokenResponse:
    return TokenResponse(
        access_token=tokens.access_token,
        expires_in=max(0, int((tokens.access_token_expires_at - now).total_seconds())),
        access_token_expires_at=tokens.access_token_expires_at,
        refresh_token=tokens.refresh_token if include_refresh_token else None,
        refresh_token_expires_at=tokens.refresh_token_expires_at,
        user=UserOut.model_validate(user),
    )


def invitation_out(
    invitation: StaffInvitation, inviter: User | None, *, now: datetime
) -> InvitationOut:
    return InvitationOut(
        id=invitation.id,
        email=invitation.email,
        role=GymRole(invitation.role),
        status=invitation.effective_status(now),
        expires_at=invitation.expires_at,
        created_at=invitation.created_at,
        invited_by=InviterOut(id=inviter.id, full_name=inviter.full_name) if inviter else None,
        accepted_at=invitation.accepted_at,
        revoked_at=invitation.revoked_at,
    )


def staff_member_out(membership: GymMembership, user: User) -> StaffMemberOut:
    return StaffMemberOut(
        id=membership.id,
        user=StaffUser.model_validate(user),
        role=GymRole(membership.role),
        status=MembershipStatus(membership.status),
        invited_by_user_id=membership.invited_by_user_id,
        joined_at=membership.created_at,
    )


def audit_log_out(entry: AuditLog, actor: User | None) -> AuditLogOut:
    return AuditLogOut(
        id=entry.id,
        occurred_at=entry.occurred_at,
        action=entry.action,
        actor=AuditActorOut(id=actor.id, full_name=actor.full_name) if actor else None,
        target_type=entry.target_type,
        target_id=entry.target_id,
        details=entry.details,
    )


# --- Milestone 2: members, plans, subscriptions ------------------------------------------


def member_out(member: Member, membership: MembershipSummary, ctx: GymContext) -> MemberOut:
    """Redacts what the caller's role may not see (contact details, private notes)."""
    contact = Permission.MEMBERS_READ_CONTACT in ctx.permissions
    notes = Permission.MEMBERS_NOTES in ctx.permissions
    return MemberOut(
        id=member.id,
        member_code=member.member_code,
        full_name=member.full_name,
        email=member.email if contact else None,
        phone=member.phone if contact else None,
        address=member.address if contact else None,
        date_of_birth=member.date_of_birth,
        gender=Gender(member.gender) if member.gender else None,
        emergency_contact_name=member.emergency_contact_name,
        emergency_contact_phone=member.emergency_contact_phone,
        joined_on=member.joined_on,
        status=MemberStatus(member.status),
        status_reason=member.status_reason,
        status_changed_at=member.status_changed_at,
        has_photo=member.has_photo,
        notes=member.notes if notes else None,
        contact_visible=contact,
        membership=membership,
        created_at=member.created_at,
        updated_at=member.updated_at,
    )


def subscription_out(
    subscription: MemberSubscription, member: Member, *, today: date
) -> SubscriptionOut:
    return SubscriptionOut(
        id=subscription.id,
        member=SubscriptionMember(
            id=member.id, member_code=member.member_code, full_name=member.full_name
        ),
        plan_id=subscription.plan_id,
        plan_name=subscription.plan_name,
        duration_value=subscription.duration_value,
        duration_unit=DurationUnit(subscription.duration_unit),
        grace_period_days=subscription.grace_period_days,
        start_date=subscription.start_date,
        end_date=subscription.end_date,
        grace_end_date=subscription.grace_end_date,
        price=subscription.price,
        discount_amount=subscription.discount_amount,
        final_amount=subscription.final_amount,
        currency=subscription.currency,
        payment_status=PaymentStatus(subscription.payment_status),
        status=subscription.effective_status(today),
        renewed_from_id=subscription.renewed_from_id,
        cancelled_at=subscription.cancelled_at,
        cancellation_reason=subscription.cancellation_reason,
        created_at=subscription.created_at,
    )


# --- Milestone 3: invoices and payments ------------------------------------------------


def invoice_out(
    invoice: Invoice,
    *,
    today: date,
    items: list[InvoiceItem] | None = None,
    pending: Decimal = ZERO,
) -> InvoiceOut:
    return InvoiceOut(
        id=invoice.id,
        invoice_number=invoice.invoice_number,
        status=invoice.effective_status(today),
        member_id=invoice.member_id,
        member_name=invoice.member_name,
        member_code=invoice.member_code,
        member_email=invoice.member_email,
        member_phone=invoice.member_phone,
        subscription_id=invoice.subscription_id,
        issue_date=invoice.issue_date,
        due_date=invoice.due_date,
        currency=invoice.currency,
        subtotal=invoice.subtotal,
        discount_total=invoice.discount_total,
        taxable_amount=invoice.taxable_amount,
        tax_label=invoice.tax_label,
        tax_rate=invoice.tax_rate,
        tax_amount=invoice.tax_amount,
        total=invoice.total,
        amount_paid=invoice.amount_paid,
        balance_due=invoice.balance_due,
        pending_amount=pending,
        business_name=invoice.business_name,
        business_address=invoice.business_address,
        tax_id_label=invoice.tax_id_label,
        tax_id=invoice.tax_id,
        notes=invoice.notes,
        footer=invoice.footer,
        cancelled_at=invoice.cancelled_at,
        cancellation_reason=invoice.cancellation_reason,
        created_at=invoice.created_at,
        items=[
            InvoiceItemOut(
                description=i.description,
                quantity=i.quantity,
                unit_price=i.unit_price,
                discount=i.discount,
                line_total=i.line_total,
                period_start=i.period_start,
                period_end=i.period_end,
            )
            for i in (items or [])
        ],
    )


def payment_out(payment: Payment, member: Member, invoice: Invoice) -> PaymentOut:
    return PaymentOut(
        id=payment.id,
        member=PaymentMemberOut(
            id=member.id, member_code=member.member_code, full_name=member.full_name
        ),
        invoice_id=invoice.id,
        invoice_number=invoice.invoice_number,
        subscription_id=payment.subscription_id,
        method=PaymentMethod(payment.method),
        method_label=payment.method_label,
        status=PaymentRecordStatus(payment.status),
        amount=payment.amount,
        refunded_amount=payment.refunded_amount,
        net_amount=payment.net_amount,
        currency=payment.currency,
        reference=payment.reference,
        provider_reference=payment.provider_reference,
        provider_transaction_id=payment.provider_transaction_id,
        receipt_number=payment.receipt_number,
        paid_at=payment.paid_at,
        notes=payment.notes,
        failure_reason=payment.failure_reason,
        has_proof=payment.has_proof,
        recorded_by_user_id=payment.recorded_by_user_id,
        verified_by_user_id=payment.verified_by_user_id,
        verified_at=payment.verified_at,
        created_at=payment.created_at,
    )


def payment_detail_out(
    payment: Payment, member: Member, invoice: Invoice, refunds: list[PaymentRefund]
) -> PaymentDetailOut:
    return PaymentDetailOut(
        **payment_out(payment, member, invoice).model_dump(),
        refunds=[
            RefundOut(
                id=r.id,
                amount=r.amount,
                reason=r.reason,
                reference=r.reference,
                refunded_at=r.refunded_at,
                refunded_by_user_id=r.refunded_by_user_id,
            )
            for r in refunds
        ],
    )
