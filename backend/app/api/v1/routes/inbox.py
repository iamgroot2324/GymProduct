"""Personal notification inbox (Milestone 5) for every signed-in role, plus members' own email
consent. A user sees only in-app notifications addressed to them: member-audience rows of
their linked member record, or staff rows targeted at their user id. The gym-wide staff
inbox (finance routes, notifications:read) is separate."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Response, status
from pydantic import BaseModel
from sqlalchemy import ColumnElement, and_, func, or_, select, update

from app.api.deps import DbSession, GymReader, PaginationDep, RequestMetaDep
from app.core.errors import NotFoundError, PermissionDeniedError
from app.db.base import utcnow
from app.models import (
    AuditAction,
    Member,
    MemberNotificationPreference,
    Notification,
    NotificationChannel,
)
from app.schemas.common import Page, RequestSchema, error_responses
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}/me", tags=["notifications"])


class InboxItem(BaseModel):
    id: uuid.UUID
    kind: str
    subject: str
    body: str
    related_type: str | None
    related_id: uuid.UUID | None
    created_at: datetime
    read_at: datetime | None


class UnreadCount(BaseModel):
    unread: int


class EmailConsent(BaseModel):
    email_reminders: bool
    has_email: bool


class EmailConsentUpdate(RequestSchema):
    email_reminders: bool


def _mine(ctx: GymContext) -> list[ColumnElement[bool]]:
    owners = [Notification.recipient_user_id == ctx.user.id]
    if ctx.membership.member_id is not None:
        owners.append(
            and_(
                Notification.audience == "member",
                Notification.member_id == ctx.membership.member_id,
            )
        )
    return [
        Notification.gym_id == ctx.gym.id,
        Notification.channel == NotificationChannel.IN_APP.value,
        or_(*owners),
    ]


@router.get(
    "/notifications",
    response_model=Page[InboxItem],
    responses=error_responses(401, 403, 404),
    summary="My notifications (newest first)",
)
async def my_notifications(
    ctx: GymReader, db: DbSession, page: PaginationDep, unread: bool = False
) -> Page[InboxItem]:
    conditions = _mine(ctx)
    if unread:
        conditions.append(Notification.read_at.is_(None))
    total = await db.scalar(select(func.count()).select_from(Notification).where(*conditions))
    rows = await db.scalars(
        select(Notification)
        .where(*conditions)
        .order_by(Notification.created_at.desc(), Notification.id)
        .limit(page.limit)
        .offset(page.offset)
    )
    return Page[InboxItem](
        items=[InboxItem.model_validate(n, from_attributes=True) for n in rows],
        total=int(total or 0),
        limit=page.limit,
        offset=page.offset,
    )


@router.get(
    "/notifications/unread-count",
    response_model=UnreadCount,
    responses=error_responses(401, 403, 404),
    summary="Number of my unread notifications",
)
async def unread_count(ctx: GymReader, db: DbSession) -> UnreadCount:
    total = await db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(*_mine(ctx), Notification.read_at.is_(None))
    )
    return UnreadCount(unread=int(total or 0))


@router.post(
    "/notifications/{notification_id}/read",
    response_model=InboxItem,
    responses=error_responses(401, 403, 404),
    summary="Mark one of my notifications as read",
)
async def mark_read(notification_id: uuid.UUID, ctx: GymReader, db: DbSession) -> InboxItem:
    note = await db.scalar(
        select(Notification).where(Notification.id == notification_id, *_mine(ctx))
    )
    if note is None:  # other users' notifications are indistinguishable from missing ones
        raise NotFoundError("Notification not found.", code="notification_not_found")
    if note.read_at is None:
        note.read_at = utcnow()
        await db.commit()
    return InboxItem.model_validate(note, from_attributes=True)


@router.post(
    "/notifications/read-all",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401, 403, 404),
    summary="Mark all my notifications as read",
)
async def mark_all_read(ctx: GymReader, db: DbSession) -> Response:
    await db.execute(
        update(Notification)
        .where(*_mine(ctx), Notification.read_at.is_(None))
        .values(read_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _member_id(ctx: GymContext) -> uuid.UUID:
    if ctx.membership.member_id is None:
        raise PermissionDeniedError(
            "Only member accounts have notification preferences here.",
            code="not_a_member_account",
        )
    return ctx.membership.member_id


@router.get(
    "/notification-preferences",
    response_model=EmailConsent,
    responses=error_responses(401, 403, 404),
    summary="My email consent (members). In-app notifications are always on.",
)
async def my_preferences(ctx: GymReader, db: DbSession) -> EmailConsent:
    member_id = _member_id(ctx)
    pref = await db.get(MemberNotificationPreference, member_id)
    member = await db.get(Member, member_id)
    return EmailConsent(
        email_reminders=bool(pref and pref.email_reminders),
        has_email=bool(member and member.email),
    )


@router.put(
    "/notification-preferences",
    response_model=EmailConsent,
    responses=error_responses(401, 403, 404, 422),
    summary="Give or withdraw my consent to reminder emails",
)
async def set_my_preferences(
    payload: EmailConsentUpdate, ctx: GymReader, db: DbSession, meta: RequestMetaDep
) -> EmailConsent:
    member_id = _member_id(ctx)
    pref = await db.get(MemberNotificationPreference, member_id)
    if pref is None:
        pref = MemberNotificationPreference(member_id=member_id, gym_id=ctx.gym.id)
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
        target_id=member_id,
        details={"email_reminders": payload.email_reminders, "self_service": True},
    )
    await db.commit()
    return await my_preferences(ctx, db)
