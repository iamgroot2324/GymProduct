"""Membership plans of one gym."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.core.errors import AppError, ConflictError, NotFoundError, UnprocessableError
from app.core.periods import DurationUnit, period_end
from app.db.errors import violates_constraint
from app.models import AuditAction, MembershipPlan
from app.schemas.plan import PlanCreate, PlanTemplate, PlanUpdate, check_duration
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext

PLAN_TEMPLATES = [
    PlanTemplate(
        key="monthly", name="Monthly", duration_value=1, duration_unit=DurationUnit.MONTHS
    ),
    PlanTemplate(
        key="quarterly", name="Quarterly", duration_value=3, duration_unit=DurationUnit.MONTHS
    ),
    PlanTemplate(
        key="half_yearly", name="Half-yearly", duration_value=6, duration_unit=DurationUnit.MONTHS
    ),
    PlanTemplate(key="yearly", name="Yearly", duration_value=1, duration_unit=DurationUnit.YEARS),
]

_SORTS: dict[str, Any] = {
    "name": MembershipPlan.name,
    "price": MembershipPlan.price,
    "created_at": MembershipPlan.created_at,
}


def _name_taken() -> ConflictError:
    return ConflictError("This gym already has a plan with this name.", code="plan_name_taken")


@dataclass(frozen=True, slots=True)
class PlanListQuery:
    q: str | None = None
    is_active: bool | None = None
    duration_unit: DurationUnit | None = None
    sort: str = "name"
    limit: int = 50
    offset: int = 0


async def list_plans(
    db: AsyncSession, *, ctx: GymContext, query: PlanListQuery
) -> tuple[list[MembershipPlan], int]:
    conditions: list[ColumnElement[bool]] = [MembershipPlan.gym_id == ctx.gym.id]
    if query.q and query.q.strip():
        term = query.q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append(MembershipPlan.name.ilike(f"%{term}%", escape="\\"))
    if query.is_active is not None:
        conditions.append(MembershipPlan.is_active.is_(query.is_active))
    if query.duration_unit is not None:
        conditions.append(MembershipPlan.duration_unit == query.duration_unit.value)
    column = _SORTS[query.sort.lstrip("-")]
    order = [column.desc() if query.sort.startswith("-") else column.asc(), MembershipPlan.id]
    total = await db.scalar(select(func.count()).select_from(MembershipPlan).where(*conditions))
    rows = await db.scalars(
        select(MembershipPlan)
        .where(*conditions)
        .order_by(*order)
        .limit(query.limit)
        .offset(query.offset)
    )
    return list(rows), int(total or 0)


async def get_plan(
    db: AsyncSession, *, ctx: GymContext, plan_id: uuid.UUID, for_update: bool = False
) -> MembershipPlan:
    stmt = select(MembershipPlan).where(
        MembershipPlan.id == plan_id, MembershipPlan.gym_id == ctx.gym.id
    )
    if for_update:
        stmt = stmt.with_for_update()
    plan = await db.scalar(stmt)
    if plan is None:
        raise NotFoundError("Membership plan not found.", code="plan_not_found")
    return plan


async def create_plan(
    db: AsyncSession, *, ctx: GymContext, data: PlanCreate, meta: RequestMeta
) -> MembershipPlan:
    if await db.scalar(
        select(MembershipPlan.id).where(
            MembershipPlan.gym_id == ctx.gym.id, MembershipPlan.name == data.name
        )
    ):
        raise _name_taken()
    plan = MembershipPlan(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        name=data.name,
        description=data.description or None,
        price=data.price,
        currency=data.currency or ctx.gym.currency,
        duration_value=data.duration_value,
        duration_unit=data.duration_unit.value,
        grace_period_days=data.grace_period_days,
        max_visits=data.max_visits,
        access_restrictions=data.access_restrictions or None,
        benefits=list(data.benefits),
        is_active=data.is_active,
        created_by_user_id=ctx.user.id,
    )
    db.add(plan)
    record_audit_event(
        db,
        action=AuditAction.PLAN_CREATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="membership_plan",
        target_id=plan.id,
        details={"name": plan.name, "price": str(plan.price), "currency": plan.currency},
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if violates_constraint(exc, "uq_membership_plans_gym_id_name"):
            raise _name_taken() from exc
        raise
    return plan


async def update_plan(
    db: AsyncSession, *, ctx: GymContext, plan_id: uuid.UUID, data: PlanUpdate, meta: RequestMeta
) -> MembershipPlan:
    """Existing subscriptions keep the terms they were sold with (they store a snapshot)."""
    plan = await get_plan(db, ctx=ctx, plan_id=plan_id, for_update=True)
    changes: dict[str, Any] = data.model_dump(exclude_unset=True)
    if "duration_unit" in changes:
        changes["duration_unit"] = changes["duration_unit"].value
    try:
        check_duration(
            changes.get("duration_value", plan.duration_value),
            DurationUnit(changes.get("duration_unit", plan.duration_unit)),
        )
    except ValueError as exc:
        raise UnprocessableError(str(exc), code="invalid_duration") from exc
    if (
        "name" in changes
        and changes["name"] != plan.name
        and await db.scalar(
            select(MembershipPlan.id).where(
                MembershipPlan.gym_id == ctx.gym.id, MembershipPlan.name == changes["name"]
            )
        )
    ):
        raise _name_taken()
    changed = sorted(name for name, value in changes.items() if getattr(plan, name) != value)
    for name in changed:
        value = changes[name]
        setattr(plan, name, None if value == "" else value)
    if changed:
        record_audit_event(
            db,
            action=AuditAction.PLAN_UPDATED,
            meta=meta,
            actor_user_id=ctx.user.id,
            gym_id=ctx.gym.id,
            target_type="membership_plan",
            target_id=plan.id,
            details={"fields": changed},
        )
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if violates_constraint(exc, "uq_membership_plans_gym_id_name"):
                raise _name_taken() from exc
            raise
    return plan


async def set_plan_active(
    db: AsyncSession, *, ctx: GymContext, plan_id: uuid.UUID, active: bool, meta: RequestMeta
) -> MembershipPlan:
    """Deactivated plans can no longer be sold; existing subscriptions are unaffected."""
    plan = await get_plan(db, ctx=ctx, plan_id=plan_id, for_update=True)
    if plan.is_active == active:
        state = "active" if active else "inactive"
        raise ConflictError(f"The plan is already {state}.", code="plan_status_unchanged")
    plan.is_active = active
    record_audit_event(
        db,
        action=AuditAction.PLAN_ACTIVATED if active else AuditAction.PLAN_DEACTIVATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="membership_plan",
        target_id=plan.id,
    )
    await db.commit()
    return plan


@dataclass(frozen=True, slots=True)
class Quote:
    start_date: date
    end_date: date
    grace_end_date: date
    price: Decimal
    discount_amount: Decimal
    final_amount: Decimal


class InvalidDiscountError(AppError):
    status_code = 422
    code = "invalid_discount"


def quote_plan(plan: MembershipPlan, start_date: date, discount: Decimal) -> Quote:
    """Dates and amounts for a subscription; exact Decimal arithmetic, 2 places."""
    price = plan.price.quantize(Decimal("0.01"))
    discount = discount.quantize(Decimal("0.01"))
    if discount < 0 or discount > price:
        raise InvalidDiscountError(
            "The discount must be between 0 and the plan price.",
            details=[
                {
                    "field": "discount_amount",
                    "message": "Must not exceed the price.",
                    "type": "value_error",
                }
            ],
        )
    end = period_end(start_date, plan.duration_value, plan.duration_unit)
    return Quote(
        start_date=start_date,
        end_date=end,
        grace_end_date=end + timedelta(days=plan.grace_period_days),
        price=price,
        discount_amount=discount,
        final_amount=price - discount,
    )
