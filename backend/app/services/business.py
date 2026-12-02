"""AI Gym Business Intelligence (Milestone 6, Stage 8): aggregated business metrics.

* Every query filters on one gym (plus RLS); only aggregates are computed - no member names,
  contact details, notes, conversations or nutrition data are read. Trainer names appear in
  the workload table (staff information owners/managers already see).
* Figures are historical facts from records. The only estimate (expected renewals) is
  computed from the gym's own observed renewal rate, labelled as an estimate, and omitted
  when there is too little history. Nothing is invented: missing data is reported as such.
* The same `overview` feeds the dashboard (API) and the `business_intelligence` chat, where
  the model receives only this aggregated JSON - never raw rows and never SQL access.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from sqlalchemy.sql.expression import ColumnClause

from app.db.base import utcnow
from app.models import (
    COLLECTED_STATUSES,
    AttendanceRecord,
    Gym,
    Member,
    MemberSubscription,
    Payment,
)
from app.models.training import (
    EmploymentStatus,
    SessionStatus,
    TrainerMember,
    TrainerMemberStatus,
    TrainerProfile,
    TrainingSession,
)

MIN_RENEWAL_HISTORY = 5
# GROUP BY the first selected expression: date_trunc/timezone arguments are bound parameters,
# so repeating the expression in GROUP BY would not match it in PostgreSQL.
FIRST_COLUMN: ColumnClause[Any] = literal_column("1")
DISCLAIMER = (
    "AI-assisted business summary from your gym's records. Historical figures are facts; "
    "anything marked 'estimate' is a projection from your own past data, not a guarantee."
)


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _add_months(day: date, months: int) -> date:
    total = day.year * 12 + day.month - 1 + months
    return date(total // 12, total % 12 + 1, 1)


def _money(value: Any) -> str:
    return str(Decimal(value or 0).quantize(Decimal("0.01")))


async def overview(db: AsyncSession, gym: Gym, *, months: int = 6) -> dict[str, Any]:
    tz = ZoneInfo(gym.timezone)
    now = utcnow()
    today = now.astimezone(tz).date()
    first_month = _add_months(_month_start(today), -(months - 1))
    month_keys = [_add_months(first_month, i) for i in range(months)]
    window_start = datetime.combine(first_month, datetime.min.time(), tz)
    insufficient: list[str] = []

    # --- Members --------------------------------------------------------------------------
    by_status = dict(
        (
            await db.execute(
                select(Member.status, func.count())
                .where(Member.gym_id == gym.id)
                .group_by(Member.status)
            )
        ).all()
    )
    joined_rows = (
        await db.execute(
            select(func.date_trunc("month", Member.joined_on), func.count())
            .where(Member.gym_id == gym.id, Member.joined_on >= first_month)
            .group_by(FIRST_COLUMN)
        )
    ).all()
    joined: dict[Any, int] = {row[0]: int(row[1]) for row in joined_rows}
    joined_by = {_d(k): int(v) for k, v in joined.items()}
    new_by_month = [{"period": m, "new_members": joined_by.get(m, 0)} for m in month_keys]

    # --- Subscriptions --------------------------------------------------------------------
    sub = MemberSubscription
    live = (sub.gym_id == gym.id, sub.cancelled_at.is_(None))
    active_now = and_(sub.start_date <= today, sub.end_date >= today)

    async def count(*conditions: Any, distinct: bool = False) -> int:
        target = func.count(func.distinct(sub.member_id)) if distinct else func.count()
        return int(await db.scalar(select(target).where(*live, *conditions)) or 0)

    grace_end = sub.end_date + func.make_interval(0, 0, 0, sub.grace_period_days)
    subscriptions = {
        "members_with_active_membership": await count(active_now, distinct=True),
        "active": await count(active_now),
        "in_grace_period": await count(sub.end_date < today, grace_end >= today),
        "expiring_next_7_days": await count(active_now, sub.end_date <= today + timedelta(days=7)),
        "expiring_next_30_days": await count(
            active_now, sub.end_date <= today + timedelta(days=30)
        ),
        "expired_last_30_days": await count(
            grace_end < today, grace_end >= today - timedelta(days=30)
        ),
    }
    later = aliased(MemberSubscription)
    renewed_expr = (
        select(later.id)
        .where(
            later.gym_id == gym.id,
            later.member_id == sub.member_id,
            later.cancelled_at.is_(None),
            later.start_date > sub.start_date,
        )
        .exists()
    )
    renewal_rows = (
        await db.execute(
            select(
                func.date_trunc("month", sub.end_date),
                func.count(),
                func.count().filter(renewed_expr),
            )
            .where(*live, sub.end_date >= first_month, sub.end_date < today)
            .group_by(FIRST_COLUMN)
        )
    ).all()
    renewals = {_d(row[0]): (int(row[1]), int(row[2])) for row in renewal_rows}
    renewal_by_month = []
    total_ended = total_renewed = 0
    for m in month_keys:
        ended, renewed = renewals.get(m, (0, 0))
        total_ended += ended
        total_renewed += renewed
        renewal_by_month.append(
            {
                "period": m,
                "ended": ended,
                "renewed": renewed,
                "not_renewed": ended - renewed,
                "renewal_rate_pct": round(renewed / ended * 100, 1) if ended else None,
            }
        )

    # --- Revenue (collected payments; same statuses as the finance module) ----------------
    local_paid = func.date_trunc("month", func.timezone(gym.timezone, Payment.paid_at))
    collected = Payment.status.in_([s.value for s in COLLECTED_STATUSES])
    paid_rows = (
        await db.execute(
            select(local_paid, func.sum(Payment.amount), func.count())
            .where(Payment.gym_id == gym.id, collected, Payment.paid_at >= window_start)
            .group_by(FIRST_COLUMN)
        )
    ).all()
    revenue_rows: dict[date, tuple[Any, int]] = {
        _d(row[0]): (row[1], int(row[2])) for row in paid_rows
    }
    revenue_by_month: list[dict[str, Any]] = [
        {
            "period": m,
            "collected": _money(revenue_rows.get(m, (0, 0))[0]),
            "payments": revenue_rows.get(m, (0, 0))[1],
        }
        for m in month_keys
    ]
    method_mix = [
        {"method": method, "payments": int(n), "collected": _money(total)}
        for method, n, total in (
            await db.execute(
                select(Payment.method, func.count(), func.sum(Payment.amount))
                .where(
                    Payment.gym_id == gym.id, collected, Payment.paid_at >= now - timedelta(days=90)
                )
                .group_by(Payment.method)
                .order_by(func.sum(Payment.amount).desc())
            )
        ).all()
    ]

    # --- Attendance -----------------------------------------------------------------------
    local_in = func.timezone(gym.timezone, AttendanceRecord.check_in_at)
    weekly = (
        await db.execute(
            select(func.date_trunc("week", local_in), func.count())
            .where(
                AttendanceRecord.gym_id == gym.id,
                AttendanceRecord.check_in_at >= now - timedelta(weeks=12),
            )
            .group_by(FIRST_COLUMN)
        )
    ).all()
    week_rows: dict[date, int] = {_d(row[0]): int(row[1]) for row in weekly}
    monday = today - timedelta(days=today.weekday())
    visits_by_week = [
        {
            "week": monday - timedelta(weeks=w),
            "visits": week_rows.get(monday - timedelta(weeks=w), 0),
        }
        for w in range(11, -1, -1)
    ]
    hourly = (
        await db.execute(
            select(func.extract("hour", local_in), func.count())
            .where(
                AttendanceRecord.gym_id == gym.id,
                AttendanceRecord.check_in_at >= now - timedelta(days=90),
            )
            .group_by(FIRST_COLUMN)
        )
    ).all()
    hour_rows: dict[int, int] = {int(row[0]): int(row[1]) for row in hourly}
    peak_hours = [{"hour": h, "check_ins": hour_rows.get(h, 0)} for h in range(24)]
    unique_visitors_30 = int(
        await db.scalar(
            select(func.count(func.distinct(AttendanceRecord.member_id))).where(
                AttendanceRecord.gym_id == gym.id,
                AttendanceRecord.check_in_at >= now - timedelta(days=30),
            )
        )
        or 0
    )

    # --- Trainers -------------------------------------------------------------------------
    links = (
        select(func.count())
        .where(
            TrainerMember.trainer_id == TrainerProfile.id,
            TrainerMember.status == TrainerMemberStatus.ACTIVE.value,
        )
        .scalar_subquery()
    )
    done = (
        select(func.count())
        .where(
            TrainingSession.trainer_id == TrainerProfile.id,
            TrainingSession.status == SessionStatus.COMPLETED.value,
            TrainingSession.starts_at >= now - timedelta(days=30),
        )
        .scalar_subquery()
    )
    upcoming = (
        select(func.count())
        .where(
            TrainingSession.trainer_id == TrainerProfile.id,
            TrainingSession.status == SessionStatus.SCHEDULED.value,
            TrainingSession.starts_at >= now,
            TrainingSession.starts_at < now + timedelta(days=7),
        )
        .scalar_subquery()
    )
    trainers = [
        {
            "trainer_id": tid,
            "trainer": name,
            "active_members": int(a),
            "sessions_completed_30_days": int(b),
            "sessions_scheduled_next_7_days": int(c),
        }
        for tid, name, a, b, c in (
            await db.execute(
                select(TrainerProfile.id, TrainerProfile.full_name, links, done, upcoming)
                .where(
                    TrainerProfile.gym_id == gym.id,
                    TrainerProfile.employment_status == EmploymentStatus.ACTIVE.value,
                )
                .order_by(TrainerProfile.full_name)
            )
        ).all()
    ]

    # --- Insights (facts) and estimates ---------------------------------------------------
    facts: list[str] = []
    estimates: list[str] = []
    last_full = [r for r in revenue_by_month if r["period"] < _month_start(today)]
    if len(last_full) >= 2 and Decimal(last_full[-2]["collected"]) > 0:
        prev, cur = Decimal(last_full[-2]["collected"]), Decimal(last_full[-1]["collected"])
        change = (cur - prev) / prev * 100
        facts.append(
            f"Collected revenue in {last_full[-1]['period']:%B %Y} was {cur} {gym.currency}, "
            f"{change:+.1f}% vs {last_full[-2]['period']:%B %Y} ({prev} {gym.currency})."
        )
    elif not any(r["payments"] for r in revenue_by_month):
        insufficient.append("No collected payments in this period.")
    if total_ended:
        rate = total_renewed / total_ended
        facts.append(
            f"{total_renewed} of {total_ended} memberships that ended in this period were "
            f"renewed ({rate:.0%})."
        )
        if total_ended >= MIN_RENEWAL_HISTORY and subscriptions["expiring_next_30_days"]:
            expected = round(rate * subscriptions["expiring_next_30_days"])
            estimates.append(
                f"Estimate: at the past renewal rate ({rate:.0%}), about {expected} of the "
                f"{subscriptions['expiring_next_30_days']} memberships expiring in the next 30 "
                "days would renew. This is a projection, not a guarantee."
            )
        elif total_ended < MIN_RENEWAL_HISTORY:
            insufficient.append(
                f"Only {total_ended} memberships ended in this period - too few to estimate "
                "future renewals."
            )
    else:
        insufficient.append("No memberships ended in this period, so renewal rates are unknown.")
    if any(hour_rows.values()):
        peak = max(peak_hours, key=lambda h: h["check_ins"])
        facts.append(
            f"Busiest check-in hour over the last 90 days: {peak['hour']:02d}:00-"
            f"{(peak['hour'] + 1) % 24:02d}:00 ({peak['check_ins']} check-ins)."
        )
    else:
        insufficient.append("No check-ins recorded in the last 90 days.")
    facts.append(
        f"{subscriptions['members_with_active_membership']} members have an active membership; "
        f"{subscriptions['expiring_next_30_days']} memberships expire in the next 30 days."
    )
    return {
        "generated_at": now,
        "currency": gym.currency,
        "months": months,
        "period_start": first_month,
        "members": {
            "by_status": {k: int(v) for k, v in by_status.items()},
            "new_by_month": new_by_month,
        },
        "subscriptions": subscriptions,
        "renewals_by_month": renewal_by_month,
        "revenue_by_month": revenue_by_month,
        "payment_methods_90_days": method_mix,
        "attendance": {
            "visits_by_week": visits_by_week,
            "check_ins_by_hour_90_days": peak_hours,
            "unique_visitors_30_days": unique_visitors_30,
        },
        "trainers": trainers,
        "facts": facts,
        "estimates": estimates,
        "insufficient": insufficient,
        "disclaimer": DISCLAIMER,
    }


def _d(value: date | datetime) -> date:
    """date_trunc() returns timestamps; compare as plain dates."""
    return value.date() if isinstance(value, datetime) else value


def facts_for_model(data: dict[str, Any]) -> str:
    """Compact, aggregated JSON for the business chat (no ids)."""
    slim = {k: v for k, v in data.items() if k not in ("disclaimer", "generated_at")}
    slim["trainers"] = [{k: v for k, v in t.items() if k != "trainer_id"} for t in data["trainers"]]
    slim["attendance"] = {
        **data["attendance"],
        "check_ins_by_hour_90_days": [
            h for h in data["attendance"]["check_ins_by_hour_90_days"] if h["check_ins"]
        ],
    }
    return json.dumps(slim, default=str, separators=(",", ":"))
