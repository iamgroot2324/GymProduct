from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Request, Response
from sqlalchemy import func, select

from app.api.deps import (
    DbSession,
    FinanceAdmin,
    FinanceReader,
    GatewaysDep,
    MembersEditor,
    MembersReader,
    NotificationsReader,
    PaginationDep,
    PaymentsReader,
    RequestMetaDep,
)
from app.core.errors import NotFoundError, UnprocessableError
from app.db.base import utcnow
from app.models import AuditAction, MemberNotificationPreference, Notification
from app.schemas.common import Page, error_responses
from app.schemas.finance import (
    BillingSettingsOut,
    BillingSettingsUpdate,
    FinanceSummary,
    GatewayStatusOut,
    NotificationOut,
    NotificationPreferenceOut,
    NotificationPreferenceUpdate,
    ReminderRunOut,
    RevenuePoint,
)
from app.services import billing, finance
from app.services.audit import record_audit_event
from app.services.members import get_member, gym_today
from app.services.reminders import run_gym_reminders
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}", tags=["Finance"])
MAX_RANGE_DAYS = 732

DOCS = {
    "esewa": "https://developer.esewa.com.np/pages/Epay",
    "khalti": "https://docs.khalti.com/khalti-epayment/",
}


def _range(ctx: GymContext, date_from: date | None, date_to: date | None) -> tuple[date, date]:
    today = gym_today(ctx.gym)
    start = date_from or today.replace(day=1)
    end = date_to or today
    if end < start:
        raise UnprocessableError(
            "date_to must be on or after date_from.", code="invalid_date_range"
        )
    if (end - start).days > MAX_RANGE_DAYS:
        raise UnprocessableError(
            "The date range may span at most two years.", code="invalid_date_range"
        )
    return start, end


def _settings_out(s: object) -> BillingSettingsOut:
    return BillingSettingsOut.model_validate(s, from_attributes=True)


@router.get(
    "/finance/settings", response_model=BillingSettingsOut, responses=error_responses(401, 403, 404)
)
async def get_billing_settings(ctx: PaymentsReader, db: DbSession) -> BillingSettingsOut:
    settings = await billing.get_settings(db, ctx.gym.id)
    await db.commit()
    return _settings_out(settings)


@router.patch(
    "/finance/settings",
    response_model=BillingSettingsOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Tax, invoice numbering, payment methods and reminder settings (audited)",
)
async def update_billing_settings(
    payload: BillingSettingsUpdate, ctx: FinanceAdmin, db: DbSession, meta: RequestMetaDep
) -> BillingSettingsOut:
    changes = payload.model_dump(exclude_unset=True)
    if "enabled_methods" in changes:
        changes["enabled_methods"] = sorted({m.value for m in payload.enabled_methods or []})
    for key in ("business_name", "business_address", "tax_id", "invoice_footer", "bank_details"):
        if key in changes and changes[key] == "":
            changes[key] = None
    settings = await billing.update_settings(db, ctx=ctx, changes=changes, meta=meta)
    return _settings_out(settings)


@router.get(
    "/finance/gateways",
    response_model=list[GatewayStatusOut],
    responses=error_responses(401, 403, 404),
)
async def gateway_status(
    ctx: PaymentsReader, db: DbSession, gateways: GatewaysDep
) -> list[GatewayStatusOut]:
    settings = await billing.get_settings(db, ctx.gym.id)
    await db.commit()
    return [
        GatewayStatusOut(
            provider=name,  # type: ignore[arg-type]
            configured=gateway.configured,
            environment=gateway.environment,  # type: ignore[arg-type]
            enabled_for_gym=name in settings.enabled_methods,
            documentation=DOCS[name],
        )
        for name, gateway in gateways.items()
    ]


@router.get(
    "/finance/summary",
    response_model=FinanceSummary,
    responses=error_responses(401, 403, 404, 422),
    summary="Revenue collected, refunds, outstanding and pending (pending is never revenue)",
)
async def finance_summary(
    ctx: FinanceReader, db: DbSession, date_from: date | None = None, date_to: date | None = None
) -> FinanceSummary:
    start, end = _range(ctx, date_from, date_to)
    return FinanceSummary(**await finance.summary(db, ctx=ctx, date_from=start, date_to=end))


@router.get(
    "/finance/revenue",
    response_model=list[RevenuePoint],
    responses=error_responses(401, 403, 404, 422),
    summary="Daily or monthly net collections",
)
async def revenue(
    ctx: FinanceReader,
    db: DbSession,
    date_from: date | None = None,
    date_to: date | None = None,
    granularity: Literal["day", "month"] = "day",
) -> list[RevenuePoint]:
    today = gym_today(ctx.gym)
    default_from = (
        (today - timedelta(days=29)) if granularity == "day" else today.replace(month=1, day=1)
    )
    start, end = _range(ctx, date_from or default_from, date_to)
    return [
        RevenuePoint(**row)
        for row in await finance.revenue_series(
            db, ctx=ctx, date_from=start, date_to=end, granularity=granularity
        )
    ]


@router.get(
    "/finance/export.csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}, **error_responses(401, 403, 404, 422)},
    summary="Payments as CSV",
)
async def export_csv(
    ctx: FinanceReader, db: DbSession, date_from: date | None = None, date_to: date | None = None
) -> Response:
    start, end = _range(ctx, date_from, date_to)
    body = await finance.payments_csv(db, ctx=ctx, date_from=start, date_to=end)
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="payments_{start}_{end}.csv"',
            "Cache-Control": "private, no-store",
        },
    )


# --- Reminders & notifications -----------------------------------------------------------


@router.post(
    "/reminders/run",
    response_model=ReminderRunOut,
    responses=error_responses(401, 403, 404),
    summary="Run this gym's reminders now (the scheduler also runs them hourly)",
)
async def run_reminders_now(
    ctx: FinanceAdmin, db: DbSession, request: Request, meta: RequestMetaDep
) -> ReminderRunOut:
    result = await run_gym_reminders(db, gym=ctx.gym, sender=request.app.state.email_sender)
    record_audit_event(
        db,
        action=AuditAction.REMINDERS_RUN,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        details=result,
    )
    await db.commit()
    return ReminderRunOut(**result)


@router.get(
    "/notifications", response_model=Page[NotificationOut], responses=error_responses(401, 403, 404)
)
async def list_notifications(
    ctx: NotificationsReader,
    db: DbSession,
    page: PaginationDep,
    channel: Literal["in_app", "email"] | None = None,
    unread: bool = False,
    member_id: uuid.UUID | None = None,
) -> Page[NotificationOut]:
    # Gym-wide staff inbox: personal notifications (a member's own, or ones addressed to one
    # staff user - Milestone 5) are not listed here; they appear in /me/notifications.
    conditions = [
        Notification.gym_id == ctx.gym.id,
        Notification.audience == "staff",
        Notification.recipient_user_id.is_(None),
    ]
    if channel:
        conditions.append(Notification.channel == channel)
    if unread:
        conditions.append(Notification.read_at.is_(None))
    if member_id:
        conditions.append(Notification.member_id == member_id)
    total = await db.scalar(select(func.count()).select_from(Notification).where(*conditions))
    rows = await db.scalars(
        select(Notification)
        .where(*conditions)
        .order_by(Notification.created_at.desc())
        .limit(page.limit)
        .offset(page.offset)
    )
    return Page[NotificationOut](
        items=[NotificationOut.model_validate(n, from_attributes=True) for n in rows],
        total=int(total or 0),
        limit=page.limit,
        offset=page.offset,
    )


@router.post(
    "/notifications/{notification_id}/read",
    response_model=NotificationOut,
    responses=error_responses(401, 403, 404),
)
async def mark_read(
    notification_id: uuid.UUID, ctx: NotificationsReader, db: DbSession
) -> NotificationOut:
    note = await db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.gym_id == ctx.gym.id,
            Notification.audience == "staff",
            Notification.recipient_user_id.is_(None),
        )
    )
    if note is None:
        raise NotFoundError("Notification not found.", code="notification_not_found")
    if note.read_at is None:
        note.read_at = utcnow()
        await db.commit()
    return NotificationOut.model_validate(note, from_attributes=True)


@router.get(
    "/members/{member_id}/notification-preferences",
    response_model=NotificationPreferenceOut,
    responses=error_responses(401, 403, 404),
)
async def get_preferences(
    member_id: uuid.UUID, ctx: MembersReader, db: DbSession
) -> NotificationPreferenceOut:
    member = await get_member(db, ctx=ctx, member_id=member_id)
    pref = await db.get(MemberNotificationPreference, member.id)
    return NotificationPreferenceOut(
        member_id=member.id,
        email_reminders=bool(pref and pref.email_reminders),
        consent_recorded_at=pref.consent_recorded_at if pref else None,
    )


@router.put(
    "/members/{member_id}/notification-preferences",
    response_model=NotificationPreferenceOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Record the member's consent (or withdrawal) for reminder emails",
)
async def set_preferences(
    member_id: uuid.UUID,
    payload: NotificationPreferenceUpdate,
    ctx: MembersEditor,
    db: DbSession,
    meta: RequestMetaDep,
) -> NotificationPreferenceOut:
    member = await get_member(db, ctx=ctx, member_id=member_id)
    pref = await db.get(MemberNotificationPreference, member.id)
    if pref is None:
        pref = MemberNotificationPreference(member_id=member.id, gym_id=ctx.gym.id)
        db.add(pref)
    pref.email_reminders = payload.email_reminders
    pref.consent_recorded_at = utcnow()
    pref.consent_recorded_by_user_id = ctx.user.id
    record_audit_event(
        db,
        action=AuditAction.NOTIFICATION_PREFERENCES_UPDATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="member",
        target_id=member.id,
        details={"email_reminders": payload.email_reminders},
    )
    await db.commit()
    return NotificationPreferenceOut(
        member_id=member.id,
        email_reminders=pref.email_reminders,
        consent_recorded_at=pref.consent_recorded_at,
    )
