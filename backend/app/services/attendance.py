"""Attendance: dynamic QR credentials, eligibility, check-in/out, corrections and history.

Security model
* A QR code carries only `gnx1.<token>`: 256 random bits, no member or gym data. Only the
  token's SHA-256 digest is stored. A credential is valid for ATTENDANCE_QR_TTL_SECONDS,
  belongs to one member in one gym, and issuing a new one revokes the previous unused one.
* Consumption is one atomic UPDATE (`consumed_at IS NULL AND revoked_at IS NULL AND
  expires_at > now`), so a credential works at most once even under concurrent scans; it is
  consumed even when the check-in is then refused, so a code can never be replayed.
* The scanning staff member's gym (resolved from their membership, enforced again by RLS)
  is the only gym searched: another gym's code is simply "invalid".
* Eligibility is decided here, never by clients, using the existing subscription rules
  (MemberSubscription.effective_status): active and grace-period subscriptions allow entry;
  upcoming, expired and cancelled ones do not; visit limits are counted against the
  subscription that allowed the visit.
* The member row is locked for the duration of a check-in and a partial unique index allows
  only one open visit per member, so concurrent check-ins cannot create duplicates.
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Select, and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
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
from app.core.security import generate_opaque_token, hash_opaque_token
from app.db.base import utcnow
from app.db.errors import violates_constraint
from app.models import (
    AttendanceEvent,
    AttendanceEventAction,
    AttendanceMethod,
    AttendanceQrCredential,
    AttendanceRecord,
    AttendanceScanAttempt,
    AttendanceStatus,
    AuditAction,
    CheckOutMethod,
    Member,
    MembershipPlan,
    MemberStatus,
    MemberSubscription,
    Notification,
    NotificationChannel,
    NotificationKind,
    NotificationStatus,
    ScanOutcome,
    SubscriptionStatus,
)
from app.services.audit import record_audit_event
from app.services.members import gym_today
from app.services.payments import date_bounds
from app.services.tenancy import GymContext

QR_PREFIX = "gnx1."
MAX_QR_PAYLOAD = 120
COUNTED = (
    AttendanceStatus.CHECKED_IN.value,
    AttendanceStatus.CHECKED_OUT.value,
    AttendanceStatus.AUTO_CLOSED.value,
)


# --- Eligibility ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Eligibility:
    allowed: bool
    code: str  # "eligible" or the refusal code
    message: str
    membership_status: str  # active | grace | upcoming | expired | cancelled | none
    subscription: MemberSubscription | None
    visits_used: int | None
    visits_allowed: int | None
    access_restrictions: str | None


_REFUSALS = {
    "member_suspended": "This member is suspended and cannot check in.",
    "member_inactive": "This member is inactive and cannot check in.",
    "membership_not_started": "The membership has not started yet.",
    "membership_expired": "The membership has expired.",
    "membership_cancelled": "The membership was cancelled.",
    "no_membership": "This member has no membership plan.",
    "visit_limit_reached": "The membership's visit limit has been reached.",
}


async def visits_used(db: AsyncSession, subscription_id: uuid.UUID) -> int:
    count = await db.scalar(
        select(func.count())
        .select_from(AttendanceRecord)
        .where(
            AttendanceRecord.subscription_id == subscription_id,
            AttendanceRecord.status.in_(COUNTED),
        )
    )
    return int(count or 0)


async def evaluate_eligibility(db: AsyncSession, *, ctx: GymContext, member: Member) -> Eligibility:
    """Can this member enter today? Uses the subscription rules from Milestone 2."""
    today = gym_today(ctx.gym)

    def refuse(code: str, status: str, sub: MemberSubscription | None = None) -> Eligibility:
        message = _REFUSALS[code]
        if code == "membership_not_started" and sub is not None:
            message = f"The membership starts on {sub.start_date:%d %b %Y}."
        if code == "membership_expired" and sub is not None:
            message = f"The membership expired on {sub.grace_end_date:%d %b %Y}."
        return Eligibility(False, code, message, status, sub, None, None, None)

    subs = list(
        await db.scalars(
            select(MemberSubscription)
            .where(
                MemberSubscription.gym_id == ctx.gym.id,
                MemberSubscription.member_id == member.id,
            )
            .order_by(MemberSubscription.start_date)
        )
    )
    live = [s for s in subs if s.cancelled_at is None]
    current = next(
        (
            s
            for wanted in (SubscriptionStatus.ACTIVE, SubscriptionStatus.GRACE)
            for s in live
            if s.effective_status(today) is wanted
        ),
        None,
    )
    if member.status != MemberStatus.ACTIVE.value:
        code = (
            "member_suspended"
            if member.status == MemberStatus.SUSPENDED.value
            else "member_inactive"
        )
        return refuse(code, current.effective_status(today).value if current else "none", current)
    if current is None:
        upcoming = [s for s in live if s.effective_status(today) is SubscriptionStatus.UPCOMING]
        if upcoming:
            return refuse("membership_not_started", "upcoming", upcoming[0])
        if live:
            return refuse("membership_expired", "expired", max(live, key=lambda s: s.end_date))
        if subs:
            return refuse("membership_cancelled", "cancelled", subs[-1])
        return refuse("no_membership", "none")

    status = current.effective_status(today).value
    restrictions = await db.scalar(
        select(MembershipPlan.access_restrictions).where(MembershipPlan.id == current.plan_id)
    )
    used = await visits_used(db, current.id)
    if current.max_visits is not None and used >= current.max_visits:
        return Eligibility(
            False,
            "visit_limit_reached",
            f"All {current.max_visits} visits of this membership have been used.",
            status,
            current,
            used,
            current.max_visits,
            restrictions,
        )
    message = (
        "In grace period: renew soon."
        if status == SubscriptionStatus.GRACE.value
        else "Membership is valid."
    )
    return Eligibility(
        True, "eligible", message, status, current, used, current.max_visits, restrictions
    )


def member_brief(member: Member, eligibility: Eligibility | None = None) -> dict[str, Any]:
    """The minimum a front-desk scanner needs to recognise the person (no contact data)."""
    brief: dict[str, Any] = {
        "id": str(member.id),
        "member_code": member.member_code,
        "full_name": member.full_name,
        "status": member.status,
    }
    if eligibility is not None:
        sub = eligibility.subscription
        brief["membership_status"] = eligibility.membership_status
        brief["plan_name"] = sub.plan_name if sub else None
        brief["valid_until"] = str(sub.end_date) if sub else None
    return brief


# --- QR credentials ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IssuedQr:
    payload: str
    expires_at: datetime
    ttl_seconds: int


async def issue_qr(
    db: AsyncSession, *, ctx: GymContext, member: Member, ttl_seconds: int
) -> IssuedQr:
    """Create a fresh credential for the signed-in member and revoke their unused ones."""
    # Serialise concurrent requests from the same member so exactly one code stays live.
    await db.execute(
        select(Member.id)
        .where(Member.id == member.id, Member.gym_id == ctx.gym.id)
        .with_for_update()
    )
    now = utcnow()
    await db.execute(
        update(AttendanceQrCredential)
        .where(
            AttendanceQrCredential.gym_id == ctx.gym.id,
            AttendanceQrCredential.member_id == member.id,
            AttendanceQrCredential.consumed_at.is_(None),
            AttendanceQrCredential.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    token = generate_opaque_token()
    expires_at = now + timedelta(seconds=ttl_seconds)
    db.add(
        AttendanceQrCredential(
            id=uuid.uuid4(),
            gym_id=ctx.gym.id,
            member_id=member.id,
            issued_to_user_id=ctx.user.id,
            token_hash=hash_opaque_token(token),
            created_at=now,
            expires_at=expires_at,
        )
    )
    await db.commit()
    return IssuedQr(payload=f"{QR_PREFIX}{token}", expires_at=expires_at, ttl_seconds=ttl_seconds)


def _token_from_payload(payload: str) -> str | None:
    text = payload.strip()
    if not text.startswith(QR_PREFIX) or len(text) > MAX_QR_PAYLOAD:
        return None
    token = text[len(QR_PREFIX) :]
    if not token or not all(c.isalnum() or c in "-_" for c in token):
        return None
    return token


class ScanRejected(AppError):
    """A scan that did not result in a check-in. `outcome` is what the scan log records."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        outcome: ScanOutcome,
        member: dict[str, Any] | None = None,
    ) -> None:
        details = [{"type": "member", "member": member}] if member else None
        super().__init__(message, code=code, details=details)
        self.status_code = status_code
        self.outcome = outcome
        self.member_id = uuid.UUID(member["id"]) if member else None


async def _consume(db: AsyncSession, *, ctx: GymContext, payload: str) -> AttendanceQrCredential:
    token = _token_from_payload(payload)
    if token is None:
        raise ScanRejected(422, "invalid_qr", "Invalid QR code.", ScanOutcome.INVALID)
    token_hash = hash_opaque_token(token)
    now = utcnow()
    consumed_id = await db.scalar(
        update(AttendanceQrCredential)
        .where(
            AttendanceQrCredential.gym_id == ctx.gym.id,
            AttendanceQrCredential.token_hash == token_hash,
            AttendanceQrCredential.consumed_at.is_(None),
            AttendanceQrCredential.revoked_at.is_(None),
            AttendanceQrCredential.expires_at > now,
        )
        .values(consumed_at=now, consumed_by_user_id=ctx.user.id)
        .returning(AttendanceQrCredential.id)
    )
    if consumed_id is not None:
        credential = await db.get(AttendanceQrCredential, consumed_id)
        assert credential is not None  # noqa: S101
        return credential
    # Explain the refusal. RLS + the gym filter hide other gyms' credentials entirely.
    existing = await db.scalar(
        select(AttendanceQrCredential).where(
            AttendanceQrCredential.gym_id == ctx.gym.id,
            AttendanceQrCredential.token_hash == token_hash,
        )
    )
    if existing is None:
        raise ScanRejected(422, "invalid_qr", "Invalid QR code.", ScanOutcome.INVALID)
    if existing.consumed_at is not None:
        raise ScanRejected(
            410, "qr_already_used", "QR code already used.", ScanOutcome.ALREADY_USED
        )
    raise ScanRejected(
        410,
        "qr_expired",
        "QR code expired. Ask the member to show the code again.",
        ScanOutcome.EXPIRED,
    )


# --- Check-in / check-out ---------------------------------------------------------------------


def _event(
    db: AsyncSession,
    record: AttendanceRecord,
    action: AttendanceEventAction,
    actor: uuid.UUID | None,
    *,
    reason: str | None = None,
    previous: dict[str, Any] | None = None,
    changes: dict[str, Any] | None = None,
) -> None:
    db.add(
        AttendanceEvent(
            id=uuid.uuid4(),
            gym_id=record.gym_id,
            record_id=record.id,
            action=action.value,
            actor_user_id=actor,
            reason=reason,
            previous=previous or {},
            changes=changes or {},
        )
    )


def _snapshot(record: AttendanceRecord) -> dict[str, Any]:
    return {
        "status": record.status,
        "check_in_at": record.check_in_at.isoformat(),
        "check_out_at": record.check_out_at.isoformat() if record.check_out_at else None,
        "duration_seconds": record.duration_seconds,
    }


async def _lock_member(db: AsyncSession, ctx: GymContext, member_id: uuid.UUID) -> Member:
    member = await db.scalar(
        select(Member)
        .where(Member.id == member_id, Member.gym_id == ctx.gym.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if member is None:
        raise NotFoundError("Member not found.", code="member_not_found")
    return member


async def _close_stale_visit(
    db: AsyncSession, *, ctx: GymContext, member: Member, auto_close_hours: int
) -> AttendanceRecord | None:
    """Return the member's open visit; close it first if it is older than the limit."""
    open_visit = await db.scalar(
        select(AttendanceRecord).where(
            AttendanceRecord.gym_id == ctx.gym.id,
            AttendanceRecord.member_id == member.id,
            AttendanceRecord.status == AttendanceStatus.CHECKED_IN.value,
        )
    )
    if open_visit is None:
        return None
    if open_visit.check_in_at < utcnow() - timedelta(hours=auto_close_hours):
        _auto_close(db, open_visit)
        return None
    return open_visit


def _auto_close(db: AsyncSession, record: AttendanceRecord) -> None:
    previous = _snapshot(record)
    record.status = AttendanceStatus.AUTO_CLOSED.value
    record.check_out_method = CheckOutMethod.AUTO.value
    _event(db, record, AttendanceEventAction.AUTO_CLOSE, None, previous=previous)


def _log_scan(
    db: AsyncSession,
    ctx: GymContext,
    outcome: ScanOutcome,
    *,
    member_id: uuid.UUID | None = None,
    record_id: uuid.UUID | None = None,
) -> None:
    db.add(
        AttendanceScanAttempt(
            id=uuid.uuid4(),
            gym_id=ctx.gym.id,
            scanned_by_user_id=ctx.user.id,
            outcome=outcome.value,
            member_id=member_id,
            record_id=record_id,
        )
    )


async def _notify_denied(
    db: AsyncSession, ctx: GymContext, member: Member, eligibility: Eligibility
) -> None:
    """Staff alert (in-app, at most one per member per day) when someone who may not enter
    tries to. Never blocks or delays the scan result."""
    today = gym_today(ctx.gym)
    await db.execute(
        insert(Notification)
        .values(
            id=uuid.uuid4(),
            gym_id=ctx.gym.id,
            member_id=member.id,
            kind=NotificationKind.CHECK_IN_DENIED.value,
            channel=NotificationChannel.IN_APP.value,
            dedupe_key=f"check_in_denied:{member.id}:{today}",
            subject=f"Check-in refused: {member.full_name} ({member.member_code})",
            body=f"{member.full_name} tried to check in on {today:%d %b %Y}: {eligibility.message}",
            status=NotificationStatus.SENT.value,
            attempts=0,
            related_type="member",
            related_id=member.id,
            created_at=utcnow(),
            sent_at=utcnow(),
        )
        .on_conflict_do_nothing(index_elements=["gym_id", "channel", "dedupe_key"])
    )


def _local_time(moment: datetime, ctx: GymContext) -> str:
    return moment.astimezone(ZoneInfo(ctx.gym.timezone)).strftime("%H:%M")


def _refusal_status(code: str) -> ScanOutcome:
    if code in ("member_suspended", "member_inactive"):
        return ScanOutcome.MEMBER_NOT_ACTIVE
    if code == "visit_limit_reached":
        return ScanOutcome.VISIT_LIMIT
    return ScanOutcome.NOT_ELIGIBLE


async def _check_in(
    db: AsyncSession,
    *,
    ctx: GymContext,
    member: Member,
    method: AttendanceMethod,
    auto_close_hours: int,
    credential: AttendanceQrCredential | None = None,
    note: str | None = None,
) -> tuple[AttendanceRecord, Eligibility]:
    """Caller holds the member row lock and commits (or handles ScanRejected)."""
    eligibility = await evaluate_eligibility(db, ctx=ctx, member=member)
    brief = member_brief(member, eligibility)
    if not eligibility.allowed:
        if eligibility.code in ("member_suspended", "member_inactive", "membership_expired"):
            await _notify_denied(db, ctx, member, eligibility)
        raise ScanRejected(
            409, eligibility.code, eligibility.message, _refusal_status(eligibility.code), brief
        )
    open_visit = await _close_stale_visit(
        db, ctx=ctx, member=member, auto_close_hours=auto_close_hours
    )
    if open_visit is not None:
        brief["open_record_id"] = str(open_visit.id)
        raise ScanRejected(
            409,
            "already_checked_in",
            f"Already checked in since {_local_time(open_visit.check_in_at, ctx)}.",
            ScanOutcome.ALREADY_CHECKED_IN,
            brief,
        )
    assert eligibility.subscription is not None  # noqa: S101 - allowed implies a subscription
    record = AttendanceRecord(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        member_id=member.id,
        subscription_id=eligibility.subscription.id,
        status=AttendanceStatus.CHECKED_IN.value,
        method=method.value,
        check_in_at=utcnow(),
        qr_credential_id=credential.id if credential else None,
        note=note,
        checked_in_by_user_id=ctx.user.id,
    )
    try:
        async with db.begin_nested():  # keep the consumed credential even if this fails
            db.add(record)
            await db.flush()
    except IntegrityError as exc:
        if violates_constraint(exc, "uq_attendance_records_open_visit"):
            raise ScanRejected(
                409,
                "already_checked_in",
                "Already checked in.",
                ScanOutcome.ALREADY_CHECKED_IN,
                brief,
            ) from exc
        raise
    _event(
        db,
        record,
        AttendanceEventAction.CHECK_IN,
        ctx.user.id,
        reason=note,
        changes={"method": method.value},
    )
    return record, eligibility


async def scan_check_in(
    db: AsyncSession, *, ctx: GymContext, payload: str, auto_close_hours: int
) -> tuple[AttendanceRecord, Member, Eligibility]:
    """Validate and consume a member's QR code, then check them in."""
    try:
        credential = await _consume(db, ctx=ctx, payload=payload)
        member = await _lock_member(db, ctx, credential.member_id)
        record, eligibility = await _check_in(
            db,
            ctx=ctx,
            member=member,
            method=AttendanceMethod.QR,
            auto_close_hours=auto_close_hours,
            credential=credential,
        )
    except ScanRejected as rejected:
        _log_scan(db, ctx, rejected.outcome, member_id=rejected.member_id)
        await db.commit()  # persists the consumed credential and the scan log
        raise
    _log_scan(db, ctx, ScanOutcome.CHECKED_IN, member_id=member.id, record_id=record.id)
    await db.commit()
    return record, member, eligibility


async def manual_check_in(
    db: AsyncSession,
    *,
    ctx: GymContext,
    member_id: uuid.UUID,
    reason: str,
    auto_close_hours: int,
    meta: RequestMeta,
) -> tuple[AttendanceRecord, Member, Eligibility]:
    """Staff check a member in without a QR code (same eligibility rules; reason required)."""
    member = await _lock_member(db, ctx, member_id)
    try:
        record, eligibility = await _check_in(
            db,
            ctx=ctx,
            member=member,
            method=AttendanceMethod.MANUAL,
            auto_close_hours=auto_close_hours,
            note=reason,
        )
    except ScanRejected:
        await db.commit()  # keeps the staff alert / auto-close
        raise
    record_audit_event(
        db,
        action=AuditAction.ATTENDANCE_MANUAL_CHECK_IN,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="attendance_record",
        target_id=record.id,
        details={"member_id": str(member.id), "reason": reason},
    )
    await db.commit()
    return record, member, eligibility


async def _lock_record(db: AsyncSession, ctx: GymContext, record_id: uuid.UUID) -> AttendanceRecord:
    record = await db.scalar(
        select(AttendanceRecord)
        .where(AttendanceRecord.id == record_id, AttendanceRecord.gym_id == ctx.gym.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if record is None:
        raise NotFoundError("Attendance record not found.", code="attendance_not_found")
    return record


async def check_out(
    db: AsyncSession,
    *,
    ctx: GymContext,
    record_id: uuid.UUID,
    note: str | None,
    meta: RequestMeta,
) -> AttendanceRecord:
    record = await _lock_record(db, ctx, record_id)
    if record.status != AttendanceStatus.CHECKED_IN.value:
        raise ConflictError(
            "This visit is not open: the member is already checked out.",
            code="not_checked_in",
        )
    now = utcnow()
    previous = _snapshot(record)
    record.status = AttendanceStatus.CHECKED_OUT.value
    record.check_out_at = now
    record.check_out_method = CheckOutMethod.MANUAL.value
    record.duration_seconds = int((now - record.check_in_at).total_seconds())
    record.checked_out_by_user_id = ctx.user.id
    _event(
        db,
        record,
        AttendanceEventAction.CHECK_OUT,
        ctx.user.id,
        reason=note,
        previous=previous,
        changes={"check_out_at": now.isoformat()},
    )
    record_audit_event(
        db,
        action=AuditAction.ATTENDANCE_MANUAL_CHECK_OUT,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="attendance_record",
        target_id=record.id,
        details={"member_id": str(record.member_id), "note": note},
    )
    await db.commit()
    return record


async def check_out_member(
    db: AsyncSession, *, ctx: GymContext, member_id: uuid.UUID, note: str | None, meta: RequestMeta
) -> AttendanceRecord:
    open_id = await db.scalar(
        select(AttendanceRecord.id).where(
            AttendanceRecord.gym_id == ctx.gym.id,
            AttendanceRecord.member_id == member_id,
            AttendanceRecord.status == AttendanceStatus.CHECKED_IN.value,
        )
    )
    if open_id is None:
        raise ConflictError("This member is not checked in.", code="not_checked_in")
    return await check_out(db, ctx=ctx, record_id=open_id, note=note, meta=meta)


async def correct_record(
    db: AsyncSession,
    *,
    ctx: GymContext,
    record_id: uuid.UUID,
    check_in_at: datetime | None,
    check_out_at: datetime | None,
    reason: str,
    meta: RequestMeta,
) -> AttendanceRecord:
    """Fix the times of a visit. The previous values are kept in attendance_events."""
    record = await _lock_record(db, ctx, record_id)
    if record.status == AttendanceStatus.VOIDED.value:
        raise ConflictError("A voided record cannot be corrected.", code="attendance_voided")
    now = utcnow()
    new_in = check_in_at or record.check_in_at
    new_out = check_out_at if check_out_at is not None else record.check_out_at
    if new_in > now or (new_out is not None and new_out > now):
        raise UnprocessableError("Times cannot be in the future.", code="time_in_future")
    if new_out is not None and new_out < new_in:
        raise UnprocessableError(
            "The check-out time must be after the check-in time.", code="check_out_before_in"
        )
    if check_in_at is None and check_out_at is None:
        raise UnprocessableError("Nothing to correct.", code="nothing_to_correct")
    previous = _snapshot(record)
    record.check_in_at = new_in
    if new_out is not None:
        record.check_out_at = new_out
        record.duration_seconds = int((new_out - new_in).total_seconds())
        if record.status in (AttendanceStatus.CHECKED_IN.value, AttendanceStatus.AUTO_CLOSED.value):
            record.status = AttendanceStatus.CHECKED_OUT.value
            record.check_out_method = CheckOutMethod.MANUAL.value
            record.checked_out_by_user_id = ctx.user.id
    record.correction_reason = reason
    record.corrected_at = now
    record.corrected_by_user_id = ctx.user.id
    changes = _snapshot(record)
    _event(
        db,
        record,
        AttendanceEventAction.CORRECT,
        ctx.user.id,
        reason=reason,
        previous=previous,
        changes=changes,
    )
    record_audit_event(
        db,
        action=AuditAction.ATTENDANCE_CORRECTED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="attendance_record",
        target_id=record.id,
        details={"reason": reason, "previous": previous, "new": changes},
    )
    await db.commit()
    return record


async def void_record(
    db: AsyncSession, *, ctx: GymContext, record_id: uuid.UUID, reason: str, meta: RequestMeta
) -> AttendanceRecord:
    record = await _lock_record(db, ctx, record_id)
    if record.status == AttendanceStatus.VOIDED.value:
        raise ConflictError("This record is already voided.", code="attendance_voided")
    previous = _snapshot(record)
    now = utcnow()
    record.status = AttendanceStatus.VOIDED.value
    record.void_reason = reason
    record.voided_at = now
    record.voided_by_user_id = ctx.user.id
    _event(db, record, AttendanceEventAction.VOID, ctx.user.id, reason=reason, previous=previous)
    record_audit_event(
        db,
        action=AuditAction.ATTENDANCE_VOIDED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="attendance_record",
        target_id=record.id,
        details={"reason": reason, "previous": previous},
    )
    await db.commit()
    return record


async def auto_close_stale(db: AsyncSession, *, gym_id: uuid.UUID, auto_close_hours: int) -> int:
    """Background job: close visits left open longer than the limit (RLS context = gym)."""
    cutoff = utcnow() - timedelta(hours=auto_close_hours)
    rows = list(
        await db.scalars(
            select(AttendanceRecord)
            .where(
                AttendanceRecord.gym_id == gym_id,
                AttendanceRecord.status == AttendanceStatus.CHECKED_IN.value,
                AttendanceRecord.check_in_at < cutoff,
            )
            .with_for_update(skip_locked=True)
            .limit(500)
        )
    )
    for record in rows:
        _auto_close(db, record)
    await db.commit()
    return len(rows)


async def purge_unused_credentials(db: AsyncSession, *, gym_id: uuid.UUID) -> int:
    """Delete never-used QR credentials that expired over an hour ago (they hold no history)."""
    from sqlalchemy import delete

    result = await db.execute(
        delete(AttendanceQrCredential).where(
            AttendanceQrCredential.gym_id == gym_id,
            AttendanceQrCredential.consumed_at.is_(None),
            AttendanceQrCredential.expires_at < utcnow() - timedelta(hours=1),
        )
    )
    await db.commit()
    return int(getattr(result, "rowcount", 0) or 0)


# --- Reading ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AttendanceQuery:
    q: str | None = None
    member_id: uuid.UUID | None = None
    status: AttendanceStatus | None = None
    method: AttendanceMethod | None = None
    date_from: date | None = None
    date_to: date | None = None
    include_voided: bool = False
    sort: str = "-check_in_at"
    limit: int = 50
    offset: int = 0


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _filtered(ctx: GymContext, query: AttendanceQuery) -> Select[AttendanceRecord, Member]:
    stmt = (
        select(AttendanceRecord, Member)
        .join(Member, Member.id == AttendanceRecord.member_id)
        .where(AttendanceRecord.gym_id == ctx.gym.id)
    )
    if query.status is not None:
        stmt = stmt.where(AttendanceRecord.status == query.status.value)
    elif not query.include_voided:
        stmt = stmt.where(AttendanceRecord.status != AttendanceStatus.VOIDED.value)
    if query.method is not None:
        stmt = stmt.where(AttendanceRecord.method == query.method.value)
    if query.member_id is not None:
        stmt = stmt.where(AttendanceRecord.member_id == query.member_id)
    start, end = date_bounds(ctx.gym.timezone, query.date_from, query.date_to)
    if start is not None:
        stmt = stmt.where(AttendanceRecord.check_in_at >= start)
    if end is not None:
        stmt = stmt.where(AttendanceRecord.check_in_at < end)
    if query.q:
        term = f"%{_escape_like(query.q.strip())}%"
        stmt = stmt.where(
            or_(
                Member.full_name.ilike(term, escape="\\"),
                Member.member_code.ilike(term, escape="\\"),
            )
        )
    return stmt


_SORTS: dict[str, Any] = {
    "check_in_at": AttendanceRecord.check_in_at.asc(),
    "-check_in_at": AttendanceRecord.check_in_at.desc(),
    "member": Member.full_name.asc(),
    "-member": Member.full_name.desc(),
    "duration": AttendanceRecord.duration_seconds.asc().nulls_last(),
    "-duration": AttendanceRecord.duration_seconds.desc().nulls_last(),
}


async def list_attendance(
    db: AsyncSession, *, ctx: GymContext, query: AttendanceQuery
) -> tuple[list[tuple[AttendanceRecord, Member]], int]:
    stmt = _filtered(ctx, query)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = (
        await db.execute(
            stmt.order_by(_SORTS.get(query.sort, _SORTS["-check_in_at"]), AttendanceRecord.id)
            .limit(query.limit)
            .offset(query.offset)
        )
    ).all()
    return [(r, m) for r, m in rows], int(total or 0)


async def current_visitors(
    db: AsyncSession, *, ctx: GymContext
) -> list[tuple[AttendanceRecord, Member]]:
    rows = (
        await db.execute(
            select(AttendanceRecord, Member)
            .join(Member, Member.id == AttendanceRecord.member_id)
            .where(
                AttendanceRecord.gym_id == ctx.gym.id,
                AttendanceRecord.status == AttendanceStatus.CHECKED_IN.value,
            )
            .order_by(AttendanceRecord.check_in_at.desc())
            .limit(500)
        )
    ).all()
    return [(r, m) for r, m in rows]


async def get_record(
    db: AsyncSession, *, ctx: GymContext, record_id: uuid.UUID
) -> tuple[AttendanceRecord, Member, list[AttendanceEvent]]:
    row = (
        await db.execute(
            select(AttendanceRecord, Member)
            .join(Member, Member.id == AttendanceRecord.member_id)
            .where(AttendanceRecord.id == record_id, AttendanceRecord.gym_id == ctx.gym.id)
        )
    ).first()
    if row is None:
        raise NotFoundError("Attendance record not found.", code="attendance_not_found")
    events = list(
        await db.scalars(
            select(AttendanceEvent)
            .where(AttendanceEvent.record_id == record_id)
            .order_by(AttendanceEvent.occurred_at)
        )
    )
    return row[0], row[1], events


async def member_summary(
    db: AsyncSession, *, ctx: GymContext, member_id: uuid.UUID
) -> dict[str, Any]:
    """Totals for a member's attendance profile (voided visits excluded)."""
    today = gym_today(ctx.gym)
    counted = and_(
        AttendanceRecord.gym_id == ctx.gym.id,
        AttendanceRecord.member_id == member_id,
        AttendanceRecord.status.in_(COUNTED),
    )
    total, last, first = (
        await db.execute(
            select(
                func.count(),
                func.max(AttendanceRecord.check_in_at),
                func.min(AttendanceRecord.check_in_at),
            ).where(counted)
        )
    ).one()
    start_30, _ = date_bounds(ctx.gym.timezone, today - timedelta(days=29), None)
    last_30 = await db.scalar(
        select(func.count()).where(counted, AttendanceRecord.check_in_at >= start_30)
    )
    avg = await db.scalar(
        select(func.avg(AttendanceRecord.duration_seconds)).where(
            counted, AttendanceRecord.duration_seconds.is_not(None)
        )
    )
    local_day = func.date(func.timezone(ctx.gym.timezone, AttendanceRecord.check_in_at))
    start_84, _ = date_bounds(ctx.gym.timezone, today - timedelta(days=83), None)
    week_rows = (
        await db.execute(
            select(func.date_trunc("week", local_day).label("week"), func.count())
            .where(counted, AttendanceRecord.check_in_at >= start_84)
            .group_by("week")
        )
    ).all()
    by_week = {
        row[0].date() if hasattr(row[0], "date") else row[0]: int(row[1]) for row in week_rows
    }
    monday = today - timedelta(days=today.weekday())
    weeks = [monday - timedelta(weeks=i) for i in range(11, -1, -1)]
    return {
        "total_visits": int(total or 0),
        "visits_last_30_days": int(last_30 or 0),
        "first_visit_at": first,
        "last_visit_at": last,
        "average_duration_minutes": round(float(avg) / 60, 1) if avg is not None else None,
        "weekly": [{"week_start": w, "visits": by_week.get(w, 0)} for w in weeks],
    }


def _safe_cell(value: Any) -> str:
    """Neutralise spreadsheet formula injection (cells starting with = + - @ tab CR)."""
    text = "" if value is None else str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


CSV_LIMIT = 50_000


async def attendance_csv(db: AsyncSession, *, ctx: GymContext, query: AttendanceQuery) -> str:
    zone = ZoneInfo(ctx.gym.timezone)
    stmt = _filtered(ctx, query).order_by(AttendanceRecord.check_in_at.desc()).limit(CSV_LIMIT)
    rows = (await db.execute(stmt)).all()
    out = io.StringIO()
    out.write("﻿")  # Excel opens UTF-8 correctly with a BOM
    writer = csv.writer(out)
    writer.writerow(
        [
            "Member code",
            "Member",
            "Check-in (local)",
            "Check-out (local)",
            "Duration (minutes)",
            "Method",
            "Status",
            "Note",
            "Correction reason",
            "Void reason",
        ]
    )
    for record, member in rows:
        writer.writerow(
            [
                _safe_cell(member.member_code),
                _safe_cell(member.full_name),
                record.check_in_at.astimezone(zone).strftime("%Y-%m-%d %H:%M"),
                record.check_out_at.astimezone(zone).strftime("%Y-%m-%d %H:%M")
                if record.check_out_at
                else "",
                round(record.duration_seconds / 60) if record.duration_seconds is not None else "",
                record.method,
                record.status,
                _safe_cell(record.note),
                _safe_cell(record.correction_reason),
                _safe_cell(record.void_reason),
            ]
        )
    return out.getvalue()


# --- Member self-service ------------------------------------------------------------------------


async def self_member(db: AsyncSession, ctx: GymContext) -> Member:
    """The member record linked to the signed-in member-app login."""
    member_id = ctx.membership.member_id
    if member_id is None:
        raise PermissionDeniedError(
            "This account is not linked to a gym membership.", code="not_a_member_account"
        )
    member = await db.scalar(
        select(Member).where(Member.id == member_id, Member.gym_id == ctx.gym.id)
    )
    if member is None:
        raise NotFoundError("Member not found.", code="member_not_found")
    return member
