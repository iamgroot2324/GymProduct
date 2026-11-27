"""Attendance analytics (descriptive only - no predictions in this milestone).

All figures exclude voided visits and use the gym's local time zone for days, weeks, hours
and weekdays. Each metric is a single aggregate query over the indexed
(gym_id, check_in_at) / (gym_id, member_id, check_in_at) columns.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import ColumnElement, and_, case, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AttendanceRecord,
    AttendanceScanAttempt,
    Gym,
    Member,
    MemberStatus,
    MemberSubscription,
    ScanOutcome,
)
from app.services.attendance import COUNTED
from app.services.members import gym_today, sub_current
from app.services.payments import date_bounds
from app.services.tenancy import GymContext

DECLINE_WINDOW_DAYS = 30
INACTIVE_AFTER_DAYS = 14
LIST_LIMIT = 50


def _counted(ctx: GymContext) -> ColumnElement[bool]:
    return and_(AttendanceRecord.gym_id == ctx.gym.id, AttendanceRecord.status.in_(COUNTED))


def _local(ctx: GymContext) -> Any:
    return func.timezone(ctx.gym.timezone, AttendanceRecord.check_in_at)


async def today_overview(db: AsyncSession, *, ctx: GymContext) -> dict[str, Any]:
    today = gym_today(ctx.gym)
    start, end = date_bounds(ctx.gym.timezone, today, today)
    in_today = and_(
        _counted(ctx), AttendanceRecord.check_in_at >= start, AttendanceRecord.check_in_at < end
    )
    visits, unique = (
        await db.execute(
            select(func.count(), func.count(func.distinct(AttendanceRecord.member_id))).where(
                in_today
            )
        )
    ).one()
    current = await db.scalar(
        select(func.count()).where(
            AttendanceRecord.gym_id == ctx.gym.id, AttendanceRecord.status == "checked_in"
        )
    )
    accepted, rejected = await _scan_counts(ctx, db, today, today)
    return {
        "date": today,
        "visits": int(visits or 0),
        "unique_visitors": int(unique or 0),
        "currently_checked_in": int(current or 0),
        "scans_accepted": accepted,
        "scans_rejected": rejected,
    }


async def _scan_counts(
    ctx: GymContext, db: AsyncSession, date_from: date, date_to: date
) -> tuple[int, int]:
    start, end = date_bounds(ctx.gym.timezone, date_from, date_to)
    ok = AttendanceScanAttempt.outcome == ScanOutcome.CHECKED_IN.value
    accepted, rejected = (
        await db.execute(
            select(
                func.count().filter(ok),
                func.count().filter(~ok),
            ).where(
                AttendanceScanAttempt.gym_id == ctx.gym.id,
                AttendanceScanAttempt.occurred_at >= start,
                AttendanceScanAttempt.occurred_at < end,
            )
        )
    ).one()
    return int(accepted or 0), int(rejected or 0)


async def analytics(
    db: AsyncSession, *, ctx: GymContext, date_from: date, date_to: date
) -> dict[str, Any]:
    start, end = date_bounds(ctx.gym.timezone, date_from, date_to)
    in_range = and_(
        _counted(ctx), AttendanceRecord.check_in_at >= start, AttendanceRecord.check_in_at < end
    )
    local = _local(ctx)

    total, unique = (
        await db.execute(
            select(func.count(), func.count(func.distinct(AttendanceRecord.member_id))).where(
                in_range
            )
        )
    ).one()
    per_member = (
        select(AttendanceRecord.member_id, func.count().label("n"))
        .where(in_range)
        .group_by(AttendanceRecord.member_id)
        .subquery()
    )
    repeat = await db.scalar(select(func.count()).select_from(per_member).where(per_member.c.n > 1))
    avg_duration = await db.scalar(
        select(func.avg(AttendanceRecord.duration_seconds)).where(
            in_range, AttendanceRecord.duration_seconds.is_not(None)
        )
    )

    async def series(unit: str) -> list[dict[str, Any]]:
        bucket = func.date_trunc(unit, local).label("bucket")
        rows = (
            await db.execute(
                select(bucket, func.count(), func.count(func.distinct(AttendanceRecord.member_id)))
                .where(in_range)
                .group_by(bucket)
                .order_by(bucket)
            )
        ).all()
        found = {r[0].date(): (int(r[1]), int(r[2])) for r in rows}
        points = []
        cursor = _bucket_start(date_from, unit)
        while cursor <= date_to:
            visits, visitors = found.get(cursor, (0, 0))
            points.append({"period": cursor, "visits": visits, "unique_visitors": visitors})
            cursor = _next_bucket(cursor, unit)
        return points

    hours = dict(
        (
            await db.execute(
                select(func.extract("hour", local).label("h"), func.count())
                .where(in_range)
                .group_by("h")
            )
        ).all()
    )
    weekdays = dict(
        (
            await db.execute(
                select(func.extract("isodow", local).label("d"), func.count())
                .where(in_range)
                .group_by("d")
            )
        ).all()
    )
    accepted, rejected = await _scan_counts(ctx, db, date_from, date_to)
    return {
        "date_from": date_from,
        "date_to": date_to,
        "total_visits": int(total or 0),
        "unique_visitors": int(unique or 0),
        "repeat_visitors": int(repeat or 0),
        "average_visits_per_member": round(int(total or 0) / int(unique), 2) if unique else 0.0,
        "average_duration_minutes": round(float(avg_duration) / 60, 1)
        if avg_duration is not None
        else None,
        "scans_accepted": accepted,
        "scans_rejected": rejected,
        "daily": await series("day"),
        "weekly": await series("week"),
        "monthly": await series("month"),
        "peak_hours": [{"hour": h, "visits": int(hours.get(h, 0))} for h in range(24)],
        "weekdays": [{"weekday": d, "visits": int(weekdays.get(d, 0))} for d in range(1, 8)],
        "declining_members": await _declining(db, ctx),
        "inactive_members": await inactive_members(db, gym=ctx.gym),
    }


def _bucket_start(day: date, unit: str) -> date:
    if unit == "week":
        return day - timedelta(days=day.weekday())
    if unit == "month":
        return day.replace(day=1)
    return day


def _next_bucket(day: date, unit: str) -> date:
    if unit == "week":
        return day + timedelta(weeks=1)
    if unit == "month":
        return (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return day + timedelta(days=1)


async def _declining(db: AsyncSession, ctx: GymContext) -> list[dict[str, Any]]:
    """Members whose visits in the last 30 days fell to half (or less) of the 30 days before,
    with at least 4 visits in the earlier window."""
    today = gym_today(ctx.gym)
    recent_start, _ = date_bounds(
        ctx.gym.timezone, today - timedelta(days=DECLINE_WINDOW_DAYS - 1), None
    )
    prior_start, _ = date_bounds(
        ctx.gym.timezone, today - timedelta(days=2 * DECLINE_WINDOW_DAYS - 1), None
    )
    recent = func.count().filter(AttendanceRecord.check_in_at >= recent_start)
    prior = func.count().filter(AttendanceRecord.check_in_at < recent_start)
    rows = (
        await db.execute(
            select(
                Member.id, Member.member_code, Member.full_name, prior.label("p"), recent.label("r")
            )
            .join(Member, Member.id == AttendanceRecord.member_id)
            .where(_counted(ctx), AttendanceRecord.check_in_at >= prior_start)
            .group_by(Member.id, Member.member_code, Member.full_name)
            .having(and_(prior >= 4, recent * 2 <= prior))
            .order_by((prior - recent).desc())
            .limit(LIST_LIMIT)
        )
    ).all()
    return [
        {
            "member_id": r[0],
            "member_code": r[1],
            "full_name": r[2],
            "previous_visits": int(r[3]),
            "recent_visits": int(r[4]),
        }
        for r in rows
    ]


async def inactive_members(
    db: AsyncSession, *, gym: Gym, days: int = INACTIVE_AFTER_DAYS
) -> list[dict[str, Any]]:
    """Active members with a current membership whose last visit is older than `days`
    (or who never visited and started at least `days` ago)."""
    today = gym_today(gym)
    cutoff, _ = date_bounds(gym.timezone, today - timedelta(days=days - 1), None)
    last_visit = (
        select(func.max(AttendanceRecord.check_in_at))
        .where(
            AttendanceRecord.gym_id == gym.id,
            AttendanceRecord.status.in_(COUNTED),
            AttendanceRecord.member_id == Member.id,
        )
        .correlate(Member)
        .scalar_subquery()
    )
    has_current = (
        select(literal(1))
        .where(MemberSubscription.member_id == Member.id, sub_current(today))
        .correlate(Member)
        .exists()
    )
    started_long_ago = (
        select(literal(1))
        .where(
            MemberSubscription.member_id == Member.id,
            MemberSubscription.cancelled_at.is_(None),
            MemberSubscription.start_date <= today - timedelta(days=days),
        )
        .correlate(Member)
        .exists()
    )
    rows = (
        await db.execute(
            select(Member.id, Member.member_code, Member.full_name, last_visit.label("last"))
            .where(
                Member.gym_id == gym.id,
                Member.status == MemberStatus.ACTIVE.value,
                has_current,
                case((last_visit.is_(None), started_long_ago), else_=last_visit < cutoff),
            )
            .order_by(last_visit.asc().nulls_first(), Member.full_name)
            .limit(LIST_LIMIT)
        )
    ).all()
    return [
        {"member_id": r[0], "member_code": r[1], "full_name": r[2], "last_visit_at": r[3]}
        for r in rows
    ]
