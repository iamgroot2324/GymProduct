"""Member management within one gym. Every query is filtered by the gym resolved from the
caller's membership (`GymContext`); RLS enforces the same boundary in the database."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.core.errors import (
    AppError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.rbac import Permission
from app.db.base import utcnow
from app.db.errors import violates_constraint
from app.models import (
    AuditAction,
    Gym,
    Member,
    MemberPhoto,
    MemberStatus,
    MemberSubscription,
)
from app.schemas.member import MemberCreate, MembershipSummary, MemberUpdate
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext

MAX_PHOTO_BYTES = 2 * 1024 * 1024
EXPIRING_SOON_DAYS = 7
_PHONE_QUERY = re.compile(r"[0-9\s()+\-]+")
_SORTS: dict[str, Any] = {
    "full_name": Member.full_name,
    "joined_on": Member.joined_on,
    "member_code": Member.member_code,
    "created_at": Member.created_at,
}


def gym_today(gym: Gym) -> date:
    """Business date in the gym's own time zone (memberships start/end on local days)."""
    return datetime.now(ZoneInfo(gym.timezone)).date()


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# --- subscription-derived conditions (shared with subscriptions/stats) -------------------

S = MemberSubscription


def sub_current(today: date) -> ColumnElement[bool]:
    """Covers `today`, including the grace period."""
    return and_(
        S.cancelled_at.is_(None), S.start_date <= today, S.end_date + S.grace_period_days >= today
    )


def _has_sub(*conditions: ColumnElement[bool]) -> ColumnElement[bool]:
    return exists().where(S.member_id == Member.id, *conditions)


def membership_condition(kind: str, today: date) -> ColumnElement[bool]:
    not_cancelled = S.cancelled_at.is_(None)
    still_valid_or_future = and_(not_cancelled, S.end_date + S.grace_period_days >= today)
    if kind == "active":
        return _has_sub(sub_current(today))
    if kind == "expired":
        return and_(_has_sub(not_cancelled), ~_has_sub(still_valid_or_future))
    return ~_has_sub(not_cancelled)  # "none"


# --- reading -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MemberListQuery:
    q: str | None = None
    status: MemberStatus | None = None
    joined_from: date | None = None
    joined_to: date | None = None
    membership: str | None = None
    sort: str = "-created_at"
    limit: int = 50
    offset: int = 0


async def list_members(
    db: AsyncSession, *, ctx: GymContext, query: MemberListQuery
) -> tuple[list[Member], int]:
    conditions: list[ColumnElement[bool]] = [Member.gym_id == ctx.gym.id]
    if query.q and query.q.strip():
        term = query.q.strip()
        pattern = f"%{_escape_like(term)}%"
        matches = [
            Member.full_name.ilike(pattern, escape="\\"),
            Member.member_code.ilike(pattern, escape="\\"),
        ]
        # Searching by contact details would let roles without access to them confirm a
        # phone number or email by probing, so it is limited to roles that can see them.
        if Permission.MEMBERS_READ_CONTACT in ctx.permissions:
            matches.append(Member.email.ilike(pattern, escape="\\"))
            # Phone numbers are stored as typed ("+977 9841-000001"); a phone-like query is
            # compared digits-only so any formatting matches.
            digits = "".join(ch for ch in term if ch.isdigit())
            if len(digits) >= 3 and _PHONE_QUERY.fullmatch(term):
                matches.append(
                    func.regexp_replace(Member.phone, "[^0-9]", "", "g").like(f"%{digits}%")
                )
        conditions.append(or_(*matches))
    if query.status is not None:
        conditions.append(Member.status == query.status.value)
    if query.joined_from is not None:
        conditions.append(Member.joined_on >= query.joined_from)
    if query.joined_to is not None:
        conditions.append(Member.joined_on <= query.joined_to)
    if query.membership is not None:
        conditions.append(membership_condition(query.membership, gym_today(ctx.gym)))

    descending = query.sort.startswith("-")
    column = _SORTS[query.sort.lstrip("-")]
    order = [column.desc() if descending else column.asc(), Member.id]

    total = await db.scalar(select(func.count()).select_from(Member).where(*conditions))
    rows = await db.scalars(
        select(Member).where(*conditions).order_by(*order).limit(query.limit).offset(query.offset)
    )
    return list(rows), int(total or 0)


async def get_member(
    db: AsyncSession, *, ctx: GymContext, member_id: uuid.UUID, for_update: bool = False
) -> Member:
    stmt = select(Member).where(Member.id == member_id, Member.gym_id == ctx.gym.id)
    if for_update:
        stmt = stmt.with_for_update()
    member = await db.scalar(stmt)
    if member is None:
        raise NotFoundError("Member not found.", code="member_not_found")
    return member


def summarize_membership(subscriptions: list[MemberSubscription], today: date) -> MembershipSummary:
    """Pick the subscription that best describes the member's standing today."""
    live = [s for s in subscriptions if s.cancelled_at is None]
    for wanted in ("active", "grace", "upcoming"):
        candidates = sorted(
            (s for s in live if s.effective_status(today).value == wanted),
            key=lambda s: s.start_date,
        )
        if candidates:
            chosen = candidates[0]
            return MembershipSummary(
                status=wanted,
                subscription_id=chosen.id,
                plan_name=chosen.plan_name,
                start_date=chosen.start_date,
                end_date=chosen.end_date,
            )
    if live:
        last = max(live, key=lambda s: s.end_date)
        return MembershipSummary(
            status="expired",
            subscription_id=last.id,
            plan_name=last.plan_name,
            start_date=last.start_date,
            end_date=last.end_date,
        )
    return MembershipSummary(status="none")


async def membership_summaries(
    db: AsyncSession, *, ctx: GymContext, member_ids: list[uuid.UUID]
) -> dict[uuid.UUID, MembershipSummary]:
    today = gym_today(ctx.gym)
    result: dict[uuid.UUID, list[MemberSubscription]] = {member_id: [] for member_id in member_ids}
    if member_ids:
        rows = await db.scalars(
            select(MemberSubscription).where(
                MemberSubscription.gym_id == ctx.gym.id,
                MemberSubscription.member_id.in_(member_ids),
                MemberSubscription.cancelled_at.is_(None),
            )
        )
        for sub in rows:
            result[sub.member_id].append(sub)
    return {member_id: summarize_membership(subs, today) for member_id, subs in result.items()}


async def member_stats(db: AsyncSession, *, ctx: GymContext) -> dict[str, int]:
    today = gym_today(ctx.gym)
    month_start = today.replace(day=1)
    gym_members = Member.gym_id == ctx.gym.id
    counts = (
        await db.execute(
            select(
                func.count(),
                func.count().filter(Member.status == MemberStatus.ACTIVE.value),
                func.count().filter(Member.status == MemberStatus.INACTIVE.value),
                func.count().filter(Member.status == MemberStatus.SUSPENDED.value),
                func.count().filter(Member.joined_on >= month_start),
                func.count().filter(membership_condition("active", today)),
                func.count().filter(membership_condition("expired", today)),
            ).where(gym_members)
        )
    ).one()
    live_subs = and_(S.gym_id == ctx.gym.id, S.cancelled_at.is_(None))
    sub_counts = (
        await db.execute(
            select(
                func.count().filter(sub_current(today)),
                func.count().filter(
                    S.start_date <= today,
                    S.end_date >= today,
                    S.end_date <= today + timedelta(days=EXPIRING_SOON_DAYS),
                ),
            ).where(live_subs)
        )
    ).one()
    return {
        "total": counts[0],
        "active": counts[1],
        "inactive": counts[2],
        "suspended": counts[3],
        "new_this_month": counts[4],
        "active_memberships": counts[5],
        "expired_memberships": counts[6],
        "active_subscriptions": sub_counts[0],
        "expiring_soon": sub_counts[1],
    }


# --- writing -----------------------------------------------------------------------------


async def _allocate_member_code(db: AsyncSession, gym_id: uuid.UUID) -> str:
    """Next code from the gym's counter. The UPDATE row-locks the gym until commit, so
    concurrent registrations in one gym get distinct numbers."""
    while True:
        seq = await db.scalar(
            text(
                "UPDATE gyms SET member_seq = member_seq + 1 "
                "WHERE id = :gym_id RETURNING member_seq"
            ),
            {"gym_id": gym_id},
        )
        code = f"M{int(seq):05d}"
        taken = await db.scalar(
            select(Member.id).where(Member.gym_id == gym_id, Member.member_code == code)
        )
        if taken is None:  # skip numbers already used by a custom code
            return code


def _require_notes_permission(ctx: GymContext) -> None:
    if Permission.MEMBERS_NOTES not in ctx.permissions:
        raise PermissionDeniedError(
            "Your role cannot read or write private member notes.", code="insufficient_permissions"
        )


async def _ensure_email_free(
    db: AsyncSession, gym_id: uuid.UUID, email: str, exclude_id: uuid.UUID | None = None
) -> None:
    stmt = select(Member.id).where(Member.gym_id == gym_id, Member.email == email)
    if exclude_id is not None:
        stmt = stmt.where(Member.id != exclude_id)
    if await db.scalar(stmt) is not None:
        raise ConflictError(
            "Another member of this gym already uses this email address.", code="member_email_taken"
        )


def _integrity_conflict(exc: IntegrityError) -> AppError | None:
    if violates_constraint(exc, "uq_members_gym_id_email"):
        return ConflictError(
            "Another member of this gym already uses this email address.", code="member_email_taken"
        )
    if violates_constraint(exc, "uq_members_gym_id_member_code"):
        return ConflictError("This member code is already in use.", code="member_code_taken")
    return None


async def create_member(
    db: AsyncSession, *, ctx: GymContext, data: MemberCreate, meta: RequestMeta
) -> Member:
    if data.notes is not None:
        _require_notes_permission(ctx)
    today = gym_today(ctx.gym)
    joined_on = data.joined_on or today
    if joined_on > today:
        raise UnprocessableError(
            "The joining date cannot be in the future.",
            code="invalid_joining_date",
            details=[
                {"field": "joined_on", "message": "Cannot be in the future.", "type": "value_error"}
            ],
        )
    if data.email:
        await _ensure_email_free(db, ctx.gym.id, data.email)
    if data.member_code:
        taken = await db.scalar(
            select(Member.id).where(
                Member.gym_id == ctx.gym.id, Member.member_code == data.member_code
            )
        )
        if taken is not None:
            raise ConflictError("This member code is already in use.", code="member_code_taken")
        code = data.member_code
    else:
        code = await _allocate_member_code(db, ctx.gym.id)

    member = Member(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        member_code=code,
        full_name=data.full_name,
        email=data.email,
        phone=data.phone,
        date_of_birth=data.date_of_birth,
        gender=data.gender.value if data.gender else None,
        address=data.address,
        emergency_contact_name=data.emergency_contact_name,
        emergency_contact_phone=data.emergency_contact_phone,
        joined_on=joined_on,
        status=MemberStatus.ACTIVE.value,
        notes=data.notes or None,
        has_photo=False,
        created_by_user_id=ctx.user.id,
    )
    db.add(member)
    record_audit_event(
        db,
        action=AuditAction.MEMBER_CREATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="member",
        target_id=member.id,
        details={"member_code": code},
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        mapped = _integrity_conflict(exc)
        if mapped:
            raise mapped from exc
        raise
    return member


async def update_member(
    db: AsyncSession,
    *,
    ctx: GymContext,
    member_id: uuid.UUID,
    data: MemberUpdate,
    meta: RequestMeta,
) -> Member:
    changes: dict[str, Any] = data.model_dump(exclude_unset=True)
    if "notes" in changes:
        _require_notes_permission(ctx)
    member = await get_member(db, ctx=ctx, member_id=member_id, for_update=True)
    if "gender" in changes and changes["gender"] is not None:
        changes["gender"] = changes["gender"].value
    if changes.get("joined_on") and changes["joined_on"] > gym_today(ctx.gym):
        raise UnprocessableError(
            "The joining date cannot be in the future.", code="invalid_joining_date"
        )
    if changes.get("email") and changes["email"] != member.email:
        await _ensure_email_free(db, ctx.gym.id, changes["email"], exclude_id=member.id)

    email = changes.get("email", member.email)
    phone = changes.get("phone", member.phone)
    if not email and not phone:
        raise UnprocessableError(
            "A member needs at least an email address or a phone number.",
            code="member_contact_required",
        )
    changed = sorted(name for name, value in changes.items() if getattr(member, name) != value)
    for name in changed:
        setattr(member, name, changes[name] if changes[name] != "" else None)
    if changed:
        # Field names only: values may be personal data and stay out of the audit log.
        record_audit_event(
            db,
            action=AuditAction.MEMBER_UPDATED,
            meta=meta,
            actor_user_id=ctx.user.id,
            gym_id=ctx.gym.id,
            target_type="member",
            target_id=member.id,
            details={"fields": changed},
        )
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            mapped = _integrity_conflict(exc)
            if mapped:
                raise mapped from exc
            raise
    return member


async def change_member_status(
    db: AsyncSession,
    *,
    ctx: GymContext,
    member_id: uuid.UUID,
    status: MemberStatus,
    reason: str | None,
    meta: RequestMeta,
) -> Member:
    member = await get_member(db, ctx=ctx, member_id=member_id, for_update=True)
    if member.status == status.value:
        raise ConflictError(
            f"The member is already {status.value}.", code="member_status_unchanged"
        )
    previous = member.status
    member.status = status.value
    member.status_reason = reason
    member.status_changed_at = utcnow()
    record_audit_event(
        db,
        action=AuditAction.MEMBER_STATUS_CHANGED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="member",
        target_id=member.id,
        details={"from": previous, "to": status.value},
    )
    await db.commit()
    return member


# --- photos ---------------------------------------------------------------------------------


class InvalidPhotoError(AppError):
    status_code = 422
    code = "invalid_photo"


def detect_image_type(data: bytes) -> str | None:
    """Identify the image by its magic bytes; the client-declared type is never trusted."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def set_member_photo(
    db: AsyncSession, *, ctx: GymContext, member_id: uuid.UUID, data: bytes, meta: RequestMeta
) -> Member:
    if not data:
        raise InvalidPhotoError("The uploaded file is empty.")
    if len(data) > MAX_PHOTO_BYTES:
        raise InvalidPhotoError("Photos must be 2 MB or smaller.")
    content_type = detect_image_type(data)
    if content_type is None:
        raise InvalidPhotoError("Upload a JPEG, PNG or WebP image.")
    member = await get_member(db, ctx=ctx, member_id=member_id, for_update=True)
    photo = await db.get(MemberPhoto, member.id)
    if photo is None:
        photo = MemberPhoto(member_id=member.id, gym_id=ctx.gym.id)
        db.add(photo)
    photo.content_type = content_type
    photo.size_bytes = len(data)
    photo.data = data
    photo.updated_at = utcnow()
    member.has_photo = True
    record_audit_event(
        db,
        action=AuditAction.MEMBER_PHOTO_UPDATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="member",
        target_id=member.id,
        details={"content_type": content_type, "size_bytes": len(data)},
    )
    await db.commit()
    return member


async def get_member_photo(
    db: AsyncSession, *, ctx: GymContext, member_id: uuid.UUID
) -> MemberPhoto:
    member = await get_member(db, ctx=ctx, member_id=member_id)
    photo = await db.get(MemberPhoto, member.id)
    if photo is None:
        raise NotFoundError("This member has no photo.", code="photo_not_found")
    return photo


async def delete_member_photo(
    db: AsyncSession, *, ctx: GymContext, member_id: uuid.UUID, meta: RequestMeta
) -> None:
    member = await get_member(db, ctx=ctx, member_id=member_id, for_update=True)
    photo = await db.get(MemberPhoto, member.id)
    if photo is None:
        raise NotFoundError("This member has no photo.", code="photo_not_found")
    await db.delete(photo)
    member.has_photo = False
    record_audit_event(
        db,
        action=AuditAction.MEMBER_PHOTO_REMOVED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="member",
        target_id=member.id,
    )
    await db.commit()
