"""AI Gym Business Intelligence API (Milestone 6, Stage 8). Owners/managers only (ai:admin
plus the business_intelligence feature rule), the caller's AI consent and the gym's AI
switch. Natural-language questions use the Stage 1 conversation API with feature
"business_intelligence"; the model only ever sees the aggregated overview."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.api.deps import DbSession, RateLimiterDep, RequestMetaDep, SettingsDep, require_permission
from app.core.rbac import Permission
from app.models import AiFeature, AuditAction
from app.schemas.common import error_responses
from app.services import business as service
from app.services.ai import require_feature
from app.services.audit import record_audit_event
from app.services.recommendations import require_ai
from app.services.tenancy import GymContext

AiAdmin = Annotated[GymContext, Depends(require_permission(Permission.AI_ADMIN))]
router = APIRouter(prefix="/gyms/{gym_id}/ai/business", tags=["ai business intelligence"])


class BusinessOverviewOut(BaseModel):
    ai_generated: bool = True
    generated_at: datetime
    currency: str
    months: int
    period_start: date
    members: dict[str, Any]
    subscriptions: dict[str, int]
    renewals_by_month: list[dict[str, Any]]
    revenue_by_month: list[dict[str, Any]]
    payment_methods_90_days: list[dict[str, Any]]
    attendance: dict[str, Any]
    trainers: list[dict[str, Any]]
    facts: list[str]
    estimates: list[str]
    insufficient: list[str]
    disclaimer: str


@router.get(
    "/overview",
    response_model=BusinessOverviewOut,
    responses=error_responses(401, 403, 404, 422, 429, 503),
    summary="Aggregated business metrics with facts and labelled estimates",
)
async def business_overview(
    ctx: AiAdmin,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
    months: Annotated[int, Query(ge=3, le=24)] = 6,
) -> BusinessOverviewOut:
    require_feature(ctx, AiFeature.BUSINESS_INTELLIGENCE)
    await require_ai(db, ctx, settings)
    await limiter.hit("business-insights", str(ctx.user.id), settings.rate_limit("ai_request"))
    data = await service.overview(db, ctx.gym, months=months)
    record_audit_event(
        db,
        action=AuditAction.AI_REQUEST,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="gym",
        target_id=ctx.gym.id,
        details={
            "feature": AiFeature.BUSINESS_INTELLIGENCE.value,
            "kind": "overview",
            "months": months,
            "personal_data_used": False,
        },
    )
    await db.commit()
    return BusinessOverviewOut.model_validate(data)
