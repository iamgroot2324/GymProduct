from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import (
    DbSession,
    PaginationDep,
    RequestMetaDep,
    SubscriptionsCanceller,
    SubscriptionsCreator,
    SubscriptionsReader,
)
from app.api.presenters import subscription_out
from app.models import SubscriptionStatus
from app.schemas.common import Page, error_responses
from app.schemas.subscription import SubscriptionCancel, SubscriptionOut, SubscriptionRenew
from app.services import subscriptions as subscription_service
from app.services.members import gym_today
from app.services.subscriptions import SubscriptionListQuery

router = APIRouter(prefix="/gyms/{gym_id}/subscriptions", tags=["Subscriptions"])


@router.get(
    "",
    response_model=Page[SubscriptionOut],
    responses=error_responses(401, 403, 404, 422),
    summary="All subscriptions of the gym; filter by status (e.g. expired), plan or expiry window",
)
async def list_subscriptions(
    ctx: SubscriptionsReader,
    db: DbSession,
    page: PaginationDep,
    status_filter: Annotated[SubscriptionStatus | None, Query(alias="status")] = None,
    plan_id: uuid.UUID | None = None,
    expiring_within_days: Annotated[int | None, Query(ge=0, le=365)] = None,
) -> Page[SubscriptionOut]:
    rows, total = await subscription_service.list_subscriptions(
        db,
        ctx=ctx,
        query=SubscriptionListQuery(
            status=status_filter,
            plan_id=plan_id,
            expiring_within_days=expiring_within_days,
            limit=page.limit,
            offset=page.offset,
        ),
    )
    today = gym_today(ctx.gym)
    return Page[SubscriptionOut](
        items=[subscription_out(s, m, today=today) for s, m in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get(
    "/{subscription_id}", response_model=SubscriptionOut, responses=error_responses(401, 403, 404)
)
async def get_subscription(
    subscription_id: uuid.UUID, ctx: SubscriptionsReader, db: DbSession
) -> SubscriptionOut:
    subscription, member = await subscription_service.get_subscription(
        db, ctx=ctx, subscription_id=subscription_id
    )
    return subscription_out(subscription, member, today=gym_today(ctx.gym))


@router.post(
    "/{subscription_id}/renew",
    status_code=201,
    response_model=SubscriptionOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Renew: a new subscription continuing after this one (same plan by default)",
)
async def renew_subscription(
    subscription_id: uuid.UUID,
    payload: SubscriptionRenew,
    ctx: SubscriptionsCreator,
    db: DbSession,
    meta: RequestMetaDep,
) -> SubscriptionOut:
    subscription, member = await subscription_service.renew_subscription(
        db,
        ctx=ctx,
        subscription_id=subscription_id,
        plan_id=payload.plan_id,
        start_date=payload.start_date,
        discount=payload.discount_amount,
        meta=meta,
    )
    return subscription_out(subscription, member, today=gym_today(ctx.gym))


@router.post(
    "/{subscription_id}/cancel",
    response_model=SubscriptionOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Cancel an upcoming or current subscription (owner, manager)",
)
async def cancel_subscription(
    subscription_id: uuid.UUID,
    payload: SubscriptionCancel,
    ctx: SubscriptionsCanceller,
    db: DbSession,
    meta: RequestMetaDep,
) -> SubscriptionOut:
    subscription, member = await subscription_service.cancel_subscription(
        db, ctx=ctx, subscription_id=subscription_id, reason=payload.reason, meta=meta
    )
    return subscription_out(subscription, member, today=gym_today(ctx.gym))
