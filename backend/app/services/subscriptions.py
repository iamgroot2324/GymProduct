"""Member subscriptions: assign, renew, cancel, history and expiry tracking.

Business rules
--------------
* Only active members can be given a subscription, and only active plans can be sold.
* A member's non-cancelled subscriptions never overlap (checked here and guaranteed by the
  `ex_member_subscriptions_no_overlap` exclusion constraint).
* Start dates may be back-dated or scheduled up to one year from today (gym time zone).
* Plan terms and price are snapshotted; money is Decimal end to end.
* New subscriptions are always `unpaid` — recording payments is a later milestone.
"""

from __future__ import annotations

import contextlib
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.db.base import utcnow
from app.db.errors import violates_constraint
from app.models import (
    AuditAction,
    Member,
    MembershipPlan,
    MemberStatus,
    MemberSubscription,
    PaymentStatus,
    SubscriptionStatus,
)
from app.services import invoicing
from app.services.audit import record_audit_event
from app.services.members import get_member, gym_today
from app.services.plans import get_plan, quote_plan
from app.services.tenancy import GymContext

MAX_START_OFFSET = timedelta(days=366)
S = MemberSubscription


def status_condition(status: SubscriptionStatus, today: date) -> ColumnElement[bool]:
    """SQL equivalent of `MemberSubscription.effective_status`."""
    live = S.cancelled_at.is_(None)
    match status:
        case SubscriptionStatus.CANCELLED:
            return S.cancelled_at.is_not(None)
        case SubscriptionStatus.UPCOMING:
            return and_(live, S.start_date > today)
        case SubscriptionStatus.ACTIVE:
            return and_(live, S.start_date <= today, S.end_date >= today)
        case SubscriptionStatus.GRACE:
            return and_(live, S.end_date < today, S.end_date + S.grace_period_days >= today)
        case SubscriptionStatus.EXPIRED:
            return and_(live, S.end_date + S.grace_period_days < today)


def _overlap_error(existing: MemberSubscription | None = None) -> ConflictError:
    detail = (
        f" It overlaps '{existing.plan_name}' ({existing.start_date} to {existing.end_date})."
        if existing
        else ""
    )
    return ConflictError(
        "The member already has a subscription for part of this period." + detail,
        code="subscription_overlap",
    )


async def _create(
    db: AsyncSession,
    *,
    ctx: GymContext,
    member: Member,
    plan: MembershipPlan,
    start_date: date,
    discount: Decimal,
    renewed_from: MemberSubscription | None,
    meta: RequestMeta,
) -> MemberSubscription:
    if member.status != MemberStatus.ACTIVE.value:
        raise ConflictError(
            f"The member is {member.status}; reactivate them before assigning a plan.",
            code="member_not_active",
        )
    if not plan.is_active:
        raise ConflictError("This plan is inactive and cannot be sold.", code="plan_inactive")
    today = gym_today(ctx.gym)
    if abs(start_date - today) > MAX_START_OFFSET:
        raise UnprocessableError(
            "The start date must be within one year of today.",
            code="invalid_start_date",
            details=[
                {
                    "field": "start_date",
                    "message": "Must be within one year of today.",
                    "type": "value_error",
                }
            ],
        )
    quote = quote_plan(plan, start_date, discount)

    clash = await db.scalar(
        select(MemberSubscription)
        .where(
            MemberSubscription.gym_id == ctx.gym.id,
            MemberSubscription.member_id == member.id,
            MemberSubscription.cancelled_at.is_(None),
            MemberSubscription.start_date <= quote.end_date,
            MemberSubscription.end_date >= quote.start_date,
        )
        .limit(1)
    )
    if clash is not None:
        raise _overlap_error(clash)

    subscription = MemberSubscription(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        member_id=member.id,
        plan_id=plan.id,
        plan_name=plan.name,
        duration_value=plan.duration_value,
        duration_unit=plan.duration_unit,
        grace_period_days=plan.grace_period_days,
        max_visits=plan.max_visits,
        start_date=quote.start_date,
        end_date=quote.end_date,
        price=quote.price,
        discount_amount=quote.discount_amount,
        final_amount=quote.final_amount,
        currency=plan.currency,
        payment_status=PaymentStatus.UNPAID.value,
        renewed_from_id=renewed_from.id if renewed_from else None,
        created_by_user_id=ctx.user.id,
    )
    db.add(subscription)
    record_audit_event(
        db,
        action=AuditAction.SUBSCRIPTION_RENEWED
        if renewed_from
        else AuditAction.SUBSCRIPTION_CREATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="member_subscription",
        target_id=subscription.id,
        details={
            "member_id": str(member.id),
            "plan": plan.name,
            "start_date": quote.start_date.isoformat(),
            "end_date": quote.end_date.isoformat(),
            "final_amount": str(quote.final_amount),
            "currency": plan.currency,
            **({"renewed_from_id": str(renewed_from.id)} if renewed_from else {}),
        },
    )
    try:
        await db.flush()
    except IntegrityError as exc:  # concurrent assignment raced past the check above
        await db.rollback()
        if violates_constraint(exc, "ex_member_subscriptions_no_overlap"):
            raise _overlap_error() from exc
        raise
    # Selling a subscription issues its invoice in the same transaction (Milestone 3).
    await invoicing.create_invoice_for_subscription(
        db, ctx=ctx, subscription=subscription, member=member, meta=meta
    )
    await db.commit()
    return subscription


async def assign_plan(
    db: AsyncSession,
    *,
    ctx: GymContext,
    member_id: uuid.UUID,
    plan_id: uuid.UUID,
    start_date: date | None,
    discount: Decimal,
    meta: RequestMeta,
) -> tuple[MemberSubscription, Member]:
    # Locking the member serializes concurrent assignments for the same person.
    member = await get_member(db, ctx=ctx, member_id=member_id, for_update=True)
    plan = await get_plan(db, ctx=ctx, plan_id=plan_id)
    subscription = await _create(
        db,
        ctx=ctx,
        member=member,
        plan=plan,
        start_date=start_date or gym_today(ctx.gym),
        discount=discount,
        renewed_from=None,
        meta=meta,
    )
    return subscription, member


async def get_subscription(
    db: AsyncSession, *, ctx: GymContext, subscription_id: uuid.UUID, for_update: bool = False
) -> tuple[MemberSubscription, Member]:
    stmt = (
        select(MemberSubscription, Member)
        .join(Member, Member.id == MemberSubscription.member_id)
        .where(MemberSubscription.id == subscription_id, MemberSubscription.gym_id == ctx.gym.id)
    )
    if for_update:
        stmt = stmt.with_for_update(of=MemberSubscription)
    row = (await db.execute(stmt)).first()
    if row is None:
        raise NotFoundError("Subscription not found.", code="subscription_not_found")
    subscription, member = row
    return subscription, member


async def renew_subscription(
    db: AsyncSession,
    *,
    ctx: GymContext,
    subscription_id: uuid.UUID,
    plan_id: uuid.UUID | None,
    start_date: date | None,
    discount: Decimal,
    meta: RequestMeta,
) -> tuple[MemberSubscription, Member]:
    source, _ = await get_subscription(db, ctx=ctx, subscription_id=subscription_id)
    if source.cancelled_at is not None:
        raise ConflictError(
            "A cancelled subscription cannot be renewed.", code="subscription_cancelled"
        )
    member = await get_member(db, ctx=ctx, member_id=source.member_id, for_update=True)
    plan = await get_plan(db, ctx=ctx, plan_id=plan_id or source.plan_id)
    today = gym_today(ctx.gym)
    # Continue seamlessly from the current period, or start today if it already lapsed.
    default_start = max(source.end_date + timedelta(days=1), today)
    subscription = await _create(
        db,
        ctx=ctx,
        member=member,
        plan=plan,
        start_date=start_date or default_start,
        discount=discount,
        renewed_from=source,
        meta=meta,
    )
    return subscription, member


async def cancel_subscription(
    db: AsyncSession, *, ctx: GymContext, subscription_id: uuid.UUID, reason: str, meta: RequestMeta
) -> tuple[MemberSubscription, Member]:
    subscription, member = await get_subscription(
        db, ctx=ctx, subscription_id=subscription_id, for_update=True
    )
    status = subscription.effective_status(gym_today(ctx.gym))
    if status in (SubscriptionStatus.CANCELLED, SubscriptionStatus.EXPIRED):
        raise ConflictError(
            f"Only upcoming or current subscriptions can be cancelled; this one is {status.value}.",
            code="subscription_not_cancellable",
        )
    subscription.cancelled_at = utcnow()
    subscription.cancelled_by_user_id = ctx.user.id
    subscription.cancellation_reason = reason
    record_audit_event(
        db,
        action=AuditAction.SUBSCRIPTION_CANCELLED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="member_subscription",
        target_id=subscription.id,
        details={"member_id": str(member.id), "previous_status": status.value},
    )
    # An invoice with no money held is cancelled with the subscription; otherwise it stays
    # so that any refund is recorded explicitly before the invoice can be cancelled.
    invoice = await invoicing.invoice_for_subscription(db, subscription.id)
    if invoice is not None and invoice.amount_paid == 0:
        with contextlib.suppress(ConflictError):  # pending payments: resolve first
            await invoicing.cancel_invoice(
                db,
                ctx=ctx,
                invoice_id=invoice.id,
                reason=f"Subscription cancelled: {reason}",
                meta=meta,
                commit=False,
            )
    await db.commit()
    return subscription, member


async def member_history(
    db: AsyncSession, *, ctx: GymContext, member_id: uuid.UUID
) -> tuple[list[MemberSubscription], Member]:
    member = await get_member(db, ctx=ctx, member_id=member_id)
    rows = await db.scalars(
        select(MemberSubscription)
        .where(MemberSubscription.gym_id == ctx.gym.id, MemberSubscription.member_id == member.id)
        .order_by(MemberSubscription.start_date.desc(), MemberSubscription.created_at.desc())
    )
    return list(rows), member


@dataclass(frozen=True, slots=True)
class SubscriptionListQuery:
    status: SubscriptionStatus | None = None
    plan_id: uuid.UUID | None = None
    expiring_within_days: int | None = None
    limit: int = 50
    offset: int = 0


async def list_subscriptions(
    db: AsyncSession, *, ctx: GymContext, query: SubscriptionListQuery
) -> tuple[list[tuple[MemberSubscription, Member]], int]:
    today = gym_today(ctx.gym)
    conditions: list[ColumnElement[bool]] = [MemberSubscription.gym_id == ctx.gym.id]
    if query.status is not None:
        conditions.append(status_condition(query.status, today))
    if query.plan_id is not None:
        conditions.append(MemberSubscription.plan_id == query.plan_id)
    if query.expiring_within_days is not None:
        conditions += [
            status_condition(SubscriptionStatus.ACTIVE, today),
            MemberSubscription.end_date <= today + timedelta(days=query.expiring_within_days),
        ]
    total = await db.scalar(select(func.count()).select_from(MemberSubscription).where(*conditions))
    rows = (
        await db.execute(
            select(MemberSubscription, Member)
            .join(Member, Member.id == MemberSubscription.member_id)
            .where(*conditions)
            .order_by(MemberSubscription.end_date.asc(), MemberSubscription.id)
            .limit(query.limit)
            .offset(query.offset)
        )
    ).all()
    return [(sub, member) for sub, member in rows], int(total or 0)
