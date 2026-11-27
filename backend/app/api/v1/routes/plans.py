from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status

from app.api.deps import DbSession, PaginationDep, PlansManager, PlansReader, RequestMetaDep
from app.core.periods import DurationUnit
from app.schemas.common import Page, error_responses
from app.schemas.plan import Money, PlanCreate, PlanOut, PlanQuote, PlanTemplate, PlanUpdate
from app.services import plans as plan_service
from app.services.members import gym_today
from app.services.plans import PLAN_TEMPLATES, PlanListQuery

router = APIRouter(prefix="/gyms/{gym_id}/plans", tags=["Membership plans"])


@router.get(
    "/templates",
    response_model=list[PlanTemplate],
    responses=error_responses(401, 403, 404),
    summary="Predefined durations: monthly, quarterly, half-yearly, yearly",
)
async def plan_templates(ctx: PlansReader) -> list[PlanTemplate]:
    return PLAN_TEMPLATES


@router.get(
    "",
    response_model=Page[PlanOut],
    responses=error_responses(401, 403, 404, 422),
    summary="List/search membership plans",
)
async def list_plans(
    ctx: PlansReader,
    db: DbSession,
    page: PaginationDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    is_active: bool | None = None,
    duration_unit: DurationUnit | None = None,
    sort: Literal["name", "-name", "price", "-price", "created_at", "-created_at"] = "name",
) -> Page[PlanOut]:
    plans, total = await plan_service.list_plans(
        db,
        ctx=ctx,
        query=PlanListQuery(
            q=q,
            is_active=is_active,
            duration_unit=duration_unit,
            sort=sort,
            limit=page.limit,
            offset=page.offset,
        ),
    )
    return Page[PlanOut](
        items=[PlanOut.model_validate(p) for p in plans],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=PlanOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Create a membership plan (owner, manager)",
)
async def create_plan(
    payload: PlanCreate, ctx: PlansManager, db: DbSession, meta: RequestMetaDep
) -> PlanOut:
    return PlanOut.model_validate(
        await plan_service.create_plan(db, ctx=ctx, data=payload, meta=meta)
    )


@router.get("/{plan_id}", response_model=PlanOut, responses=error_responses(401, 403, 404))
async def get_plan(plan_id: uuid.UUID, ctx: PlansReader, db: DbSession) -> PlanOut:
    return PlanOut.model_validate(await plan_service.get_plan(db, ctx=ctx, plan_id=plan_id))


@router.patch(
    "/{plan_id}",
    response_model=PlanOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Update a plan; existing subscriptions keep their original terms",
)
async def update_plan(
    plan_id: uuid.UUID, payload: PlanUpdate, ctx: PlansManager, db: DbSession, meta: RequestMetaDep
) -> PlanOut:
    plan = await plan_service.update_plan(db, ctx=ctx, plan_id=plan_id, data=payload, meta=meta)
    return PlanOut.model_validate(plan)


@router.post(
    "/{plan_id}/activate", response_model=PlanOut, responses=error_responses(401, 403, 404, 409)
)
async def activate_plan(
    plan_id: uuid.UUID, ctx: PlansManager, db: DbSession, meta: RequestMetaDep
) -> PlanOut:
    plan = await plan_service.set_plan_active(db, ctx=ctx, plan_id=plan_id, active=True, meta=meta)
    return PlanOut.model_validate(plan)


@router.post(
    "/{plan_id}/deactivate", response_model=PlanOut, responses=error_responses(401, 403, 404, 409)
)
async def deactivate_plan(
    plan_id: uuid.UUID, ctx: PlansManager, db: DbSession, meta: RequestMetaDep
) -> PlanOut:
    plan = await plan_service.set_plan_active(db, ctx=ctx, plan_id=plan_id, active=False, meta=meta)
    return PlanOut.model_validate(plan)


@router.get(
    "/{plan_id}/quote",
    response_model=PlanQuote,
    responses=error_responses(401, 403, 404, 422),
    summary="Preview expiry date and amount for a start date and discount",
)
async def quote_plan(
    plan_id: uuid.UUID,
    ctx: PlansReader,
    db: DbSession,
    start_date: date | None = None,
    discount_amount: Annotated[Money, Query()] = Decimal("0.00"),
) -> PlanQuote:
    plan = await plan_service.get_plan(db, ctx=ctx, plan_id=plan_id)
    quote = plan_service.quote_plan(plan, start_date or gym_today(ctx.gym), discount_amount)
    return PlanQuote(
        plan_id=plan.id,
        start_date=quote.start_date,
        end_date=quote.end_date,
        grace_end_date=quote.grace_end_date,
        price=quote.price,
        discount_amount=quote.discount_amount,
        final_amount=quote.final_amount,
        currency=plan.currency,
    )
