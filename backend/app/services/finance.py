"""Financial reporting.

Definitions (all amounts are exact Decimals):
* collected (gross): payments whose money was received — status completed, refunded or
  partially_refunded — by `paid_at`. Pending, failed and cancelled payments are never revenue.
* refunded: refund records by `refunded_at`.
* net collected = collected - refunded (in the same period).
* invoiced: totals of non-cancelled invoices by issue date (billed, not necessarily paid).
* outstanding: total - amount_paid of issued/partially paid invoices (as of now).
Periods are local calendar days in the gym's time zone.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, q2
from app.models import (
    COLLECTED_STATUSES,
    Invoice,
    InvoiceStatus,
    Member,
    MemberSubscription,
    Payment,
    PaymentMethod,
    PaymentRecordStatus,
    PaymentRefund,
)
from app.services.members import gym_today
from app.services.payments import date_bounds
from app.services.tenancy import GymContext

_COLLECTED = [s.value for s in COLLECTED_STATUSES]


def _dec(value: Any) -> Decimal:
    return q2(Decimal(value or 0))


async def _collected(
    db: AsyncSession, gym_id: Any, start: datetime | None, end: datetime | None
) -> tuple[Decimal, Decimal, int]:
    conditions = [Payment.gym_id == gym_id, Payment.status.in_(_COLLECTED)]
    refund_conditions = [PaymentRefund.gym_id == gym_id]
    if start is not None:
        conditions.append(Payment.paid_at >= start)
        refund_conditions.append(PaymentRefund.refunded_at >= start)
    if end is not None:
        conditions.append(Payment.paid_at < end)
        refund_conditions.append(PaymentRefund.refunded_at < end)
    gross, count = (
        await db.execute(select(func.sum(Payment.amount), func.count()).where(*conditions))
    ).one()
    refunded = await db.scalar(select(func.sum(PaymentRefund.amount)).where(*refund_conditions))
    return _dec(gross), _dec(refunded), int(count or 0)


async def summary(
    db: AsyncSession, *, ctx: GymContext, date_from: date, date_to: date
) -> dict[str, Any]:
    gym = ctx.gym
    tz = gym.timezone
    today = gym_today(gym)
    start, end = date_bounds(tz, date_from, date_to)
    gross, refunded, count = await _collected(db, gym.id, start, end)

    async def net_between(first: date, last: date) -> Decimal:
        s, e = date_bounds(tz, first, last)
        g, r, _ = await _collected(db, gym.id, s, e)
        return g - r

    open_statuses = [InvoiceStatus.ISSUED.value, InvoiceStatus.PARTIALLY_PAID.value]
    outstanding, overdue = (
        await db.execute(
            select(
                func.sum(Invoice.total - Invoice.amount_paid),
                func.sum(Invoice.total - Invoice.amount_paid).filter(Invoice.due_date < today),
            ).where(Invoice.gym_id == gym.id, Invoice.status.in_(open_statuses))
        )
    ).one()
    invoiced = await db.scalar(
        select(func.sum(Invoice.total)).where(
            Invoice.gym_id == gym.id,
            Invoice.status != InvoiceStatus.CANCELLED.value,
            Invoice.issue_date >= date_from,
            Invoice.issue_date <= date_to,
        )
    )
    pending_rows = (
        await db.execute(
            select(Payment.method, func.count(), func.sum(Payment.amount))
            .where(Payment.gym_id == gym.id, Payment.status == PaymentRecordStatus.PENDING.value)
            .group_by(Payment.method)
        )
    ).all()
    pending = {method: (int(n), _dec(total)) for method, n, total in pending_rows}
    bank = pending.get(PaymentMethod.BANK_TRANSFER.value, (0, ZERO))
    online_count = sum(n for m, (n, _) in pending.items() if m != PaymentMethod.BANK_TRANSFER.value)

    in_range = [Payment.gym_id == gym.id, Payment.status.in_(_COLLECTED)]
    if start is not None:
        in_range.append(Payment.paid_at >= start)
    if end is not None:
        in_range.append(Payment.paid_at < end)
    methods = (
        await db.execute(
            select(
                Payment.method,
                Payment.method_label,
                func.count(),
                func.sum(Payment.amount),
                func.sum(Payment.refunded_amount),
            )
            .where(*in_range)
            .group_by(Payment.method, Payment.method_label)
            .order_by(func.sum(Payment.amount).desc())
        )
    ).all()
    plans = (
        await db.execute(
            select(
                MemberSubscription.plan_name,
                func.count(),
                func.sum(Payment.amount - Payment.refunded_amount),
            )
            .join(MemberSubscription, MemberSubscription.id == Payment.subscription_id)
            .where(*in_range)
            .group_by(MemberSubscription.plan_name)
            .order_by(func.sum(Payment.amount - Payment.refunded_amount).desc())
            .limit(5)
        )
    ).all()
    week_start = today - timedelta(days=today.weekday())
    return {
        "currency": gym.currency,
        "date_from": date_from,
        "date_to": date_to,
        "collected_gross": gross,
        "refunded": refunded,
        "collected_net": gross - refunded,
        "successful_transactions": count,
        "net_today": await net_between(today, today),
        "net_this_week": await net_between(week_start, today),
        "net_this_month": await net_between(today.replace(day=1), today),
        "invoiced": _dec(invoiced),
        "outstanding": _dec(outstanding),
        "overdue": _dec(overdue),
        "pending_bank_transfers": bank[0],
        "pending_bank_transfer_amount": bank[1],
        "pending_online_payments": online_count,
        "methods": [
            {
                "method": m,
                "label": label,
                "count": int(n),
                "gross": _dec(g),
                "net": _dec(g) - _dec(r),
            }
            for m, label, n, g, r in methods
        ],
        "top_plans": [
            {"plan_name": name, "payments": int(n), "net": _dec(total)} for name, n, total in plans
        ],
    }


async def revenue_series(
    db: AsyncSession, *, ctx: GymContext, date_from: date, date_to: date, granularity: str
) -> list[dict[str, Any]]:
    tz = ctx.gym.timezone
    unit = "month" if granularity == "month" else "day"
    start, end = date_bounds(tz, date_from, date_to)
    local_paid = func.date_trunc(unit, func.timezone(tz, Payment.paid_at))
    local_refund = func.date_trunc(unit, func.timezone(tz, PaymentRefund.refunded_at))
    collected = {
        row[0].date(): (_dec(row[1]), int(row[2]))
        for row in (
            await db.execute(
                select(local_paid, func.sum(Payment.amount), func.count())
                .where(
                    Payment.gym_id == ctx.gym.id,
                    Payment.status.in_(_COLLECTED),
                    and_(Payment.paid_at >= start, Payment.paid_at < end),
                )
                .group_by(local_paid)
            )
        ).all()
    }
    refunded = {
        row[0].date(): _dec(row[1])
        for row in (
            await db.execute(
                select(local_refund, func.sum(PaymentRefund.amount))
                .where(
                    PaymentRefund.gym_id == ctx.gym.id,
                    and_(PaymentRefund.refunded_at >= start, PaymentRefund.refunded_at < end),
                )
                .group_by(local_refund)
            )
        ).all()
    }
    series: list[dict[str, Any]] = []
    cursor = date_from.replace(day=1) if unit == "month" else date_from
    while cursor <= date_to:
        gross, count = collected.get(cursor, (ZERO, 0))
        refund = refunded.get(cursor, ZERO)
        series.append(
            {
                "period": cursor,
                "collected": gross,
                "refunded": refund,
                "net": gross - refund,
                "transactions": count,
            }
        )
        if unit == "month":
            cursor = date(cursor.year + (cursor.month // 12), cursor.month % 12 + 1, 1)
        else:
            cursor += timedelta(days=1)
    return series


def _safe_cell(value: Any) -> str:
    """Neutralise spreadsheet formula injection (cells starting with = + - @)."""
    text = "" if value is None else str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


async def payments_csv(db: AsyncSession, *, ctx: GymContext, date_from: date, date_to: date) -> str:
    start, end = date_bounds(ctx.gym.timezone, date_from, date_to)
    occurred = func.coalesce(Payment.paid_at, Payment.created_at)
    rows = (
        await db.execute(
            select(Payment, Member, Invoice)
            .join(Member, Member.id == Payment.member_id)
            .join(Invoice, Invoice.id == Payment.invoice_id)
            .where(Payment.gym_id == ctx.gym.id, occurred >= start, occurred < end)
            .order_by(occurred)
        )
    ).all()
    zone = ZoneInfo(ctx.gym.timezone)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "date",
            "receipt_number",
            "invoice_number",
            "member_code",
            "member_name",
            "method",
            "method_label",
            "status",
            "amount",
            "refunded_amount",
            "net_amount",
            "currency",
            "reference",
            "provider_transaction_id",
        ]
    )
    for payment, member, invoice in rows:
        when = (payment.paid_at or payment.created_at).astimezone(zone)
        writer.writerow(
            [
                _safe_cell(v)
                for v in (
                    when.strftime("%Y-%m-%d %H:%M"),
                    payment.receipt_number,
                    invoice.invoice_number,
                    member.member_code,
                    member.full_name,
                    payment.method,
                    payment.method_label,
                    payment.status,
                    payment.amount,
                    payment.refunded_amount,
                    payment.amount - payment.refunded_amount,
                    payment.currency,
                    payment.reference,
                    payment.provider_transaction_id,
                )
            ]
        )
    return buffer.getvalue()
