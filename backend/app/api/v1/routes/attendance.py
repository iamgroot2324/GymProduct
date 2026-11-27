"""Attendance: QR scanning, manual check-in/out, history, corrections, analytics, CSV,
member-app access and the member's own QR code (Milestone 4).

The gym in the URL is only a selector; every route resolves the caller's membership in it
(404 for other gyms) and checks a permission, and RLS limits queries to that gym.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Query, Response, status
from sqlalchemy import select

from app.api.deps import (
    AttendanceDesk,
    AttendanceManager,
    AttendanceReader,
    AttendanceReports,
    DbSession,
    EmailSenderDep,
    MembersEditor,
    MembersReader,
    PaginationDep,
    RateLimiterDep,
    RequestMetaDep,
    SelfAttendance,
    SettingsDep,
)
from app.core.errors import UnprocessableError
from app.db.base import utcnow
from app.models import (
    AttendanceEvent,
    AttendanceMethod,
    AttendanceRecord,
    AttendanceStatus,
    Member,
    User,
)
from app.schemas.attendance import (
    AttendanceAnalytics,
    AttendanceDetailOut,
    AttendanceEventOut,
    AttendanceMemberOut,
    AttendanceOut,
    CheckInMemberOut,
    CheckInResult,
    CheckOutRequest,
    CorrectionRequest,
    EligibilityOut,
    ManualCheckInRequest,
    MemberAppAccessOut,
    MemberAppInviteOut,
    MemberAttendanceSummary,
    MemberCheckOutRequest,
    QrCredentialOut,
    ScanRequest,
    TodayOverview,
    VoidRequest,
)
from app.schemas.common import Page, error_responses
from app.services import attendance as service
from app.services import attendance_analytics, member_access
from app.services.attendance import AttendanceQuery, Eligibility
from app.services.email import build_invitation_email, send_email_safely
from app.services.members import get_member, gym_today
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}", tags=["attendance"])

MAX_RANGE_DAYS = 366
Sort = Literal["check_in_at", "-check_in_at", "member", "-member", "duration", "-duration"]


def attendance_out(record: AttendanceRecord, member: Member) -> AttendanceOut:
    return AttendanceOut(
        id=record.id,
        member=AttendanceMemberOut(
            id=member.id, member_code=member.member_code, full_name=member.full_name
        ),
        subscription_id=record.subscription_id,
        status=AttendanceStatus(record.status),
        method=AttendanceMethod(record.method),
        check_in_at=record.check_in_at,
        check_out_at=record.check_out_at,
        check_out_method="auto"
        if record.check_out_method == "auto"
        else ("manual" if record.check_out_method == "manual" else None),
        duration_seconds=record.duration_seconds,
        note=record.note,
        checked_in_by_user_id=record.checked_in_by_user_id,
        checked_out_by_user_id=record.checked_out_by_user_id,
        correction_reason=record.correction_reason,
        corrected_at=record.corrected_at,
        void_reason=record.void_reason,
        voided_at=record.voided_at,
        created_at=record.created_at,
    )


def eligibility_out(e: Eligibility) -> EligibilityOut:
    sub = e.subscription
    return EligibilityOut(
        allowed=e.allowed,
        code=e.code,
        message=e.message,
        membership_status=e.membership_status,
        plan_name=sub.plan_name if sub else None,
        start_date=sub.start_date if sub else None,
        end_date=sub.end_date if sub else None,
        grace_end_date=sub.grace_end_date if sub else None,
        visits_used=e.visits_used,
        visits_allowed=e.visits_allowed,
        access_restrictions=e.access_restrictions,
    )


def check_in_result(record: AttendanceRecord, member: Member, e: Eligibility) -> CheckInResult:
    sub = e.subscription
    used = (e.visits_used or 0) + 1 if e.visits_allowed is not None else e.visits_used
    return CheckInResult(
        record=attendance_out(record, member),
        member=CheckInMemberOut(
            id=member.id,
            member_code=member.member_code,
            full_name=member.full_name,
            has_photo=member.has_photo,
            membership_status=e.membership_status,
            plan_name=sub.plan_name if sub else None,
            valid_until=sub.end_date if sub else None,
            visits_used=used,
            visits_allowed=e.visits_allowed,
            access_restrictions=e.access_restrictions,
        ),
        message="Checked in. " + e.message,
    )


def _range(
    ctx: GymContext, date_from: date | None, date_to: date | None, default_days: int
) -> tuple[date, date]:
    today = gym_today(ctx.gym)
    end = date_to or today
    start = date_from or end - timedelta(days=default_days - 1)
    if end < start:
        raise UnprocessableError(
            "date_to must be on or after date_from.", code="invalid_date_range"
        )
    if (end - start).days > MAX_RANGE_DAYS:
        raise UnprocessableError(
            "The date range may span at most one year.", code="invalid_date_range"
        )
    return start, end


def _query(
    ctx: GymContext,
    *,
    q: str | None,
    member_id: uuid.UUID | None,
    status_filter: AttendanceStatus | None,
    method: AttendanceMethod | None,
    date_from: date | None,
    date_to: date | None,
    include_voided: bool,
    sort: str,
    limit: int,
    offset: int,
) -> AttendanceQuery:
    if date_from and date_to and date_to < date_from:
        raise UnprocessableError(
            "date_to must be on or after date_from.", code="invalid_date_range"
        )
    return AttendanceQuery(
        q=q.strip()[:100] if q and q.strip() else None,
        member_id=member_id,
        status=status_filter,
        method=method,
        date_from=date_from,
        date_to=date_to,
        include_voided=include_voided,
        sort=sort,
        limit=limit,
        offset=offset,
    )


StatusQuery = Annotated[AttendanceStatus | None, Query(alias="status")]


# --- Front desk ---------------------------------------------------------------------------------


@router.post(
    "/attendance/scan",
    status_code=status.HTTP_201_CREATED,
    response_model=CheckInResult,
    responses=error_responses(401, 403, 404, 409, 410, 422, 429),
    summary="Check a member in from their QR code (validated and consumed server-side)",
)
async def scan(
    payload: ScanRequest,
    ctx: AttendanceDesk,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
) -> CheckInResult:
    await limiter.hit("qr-scan", str(ctx.user.id), settings.rate_limit("qr_scan"))
    record, member, eligibility = await service.scan_check_in(
        db, ctx=ctx, payload=payload.payload, auto_close_hours=settings.attendance_auto_close_hours
    )
    return check_in_result(record, member, eligibility)


@router.post(
    "/attendance/check-in",
    status_code=status.HTTP_201_CREATED,
    response_model=CheckInResult,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Manual check-in without a QR code (same eligibility rules; reason required)",
)
async def manual_check_in(
    payload: ManualCheckInRequest,
    ctx: AttendanceDesk,
    db: DbSession,
    settings: SettingsDep,
    meta: RequestMetaDep,
) -> CheckInResult:
    record, member, eligibility = await service.manual_check_in(
        db,
        ctx=ctx,
        member_id=payload.member_id,
        reason=payload.reason,
        auto_close_hours=settings.attendance_auto_close_hours,
        meta=meta,
    )
    return check_in_result(record, member, eligibility)


@router.post(
    "/attendance/check-out",
    response_model=AttendanceOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Check out a member's open visit",
)
async def check_out_member(
    payload: MemberCheckOutRequest, ctx: AttendanceDesk, db: DbSession, meta: RequestMetaDep
) -> AttendanceOut:
    record = await service.check_out_member(
        db, ctx=ctx, member_id=payload.member_id, note=payload.note, meta=meta
    )
    member = await get_member(db, ctx=ctx, member_id=record.member_id)
    return attendance_out(record, member)


@router.post(
    "/attendance/{record_id}/check-out",
    response_model=AttendanceOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Check out an open visit",
)
async def check_out(
    record_id: uuid.UUID,
    ctx: AttendanceDesk,
    db: DbSession,
    meta: RequestMetaDep,
    payload: CheckOutRequest | None = None,
) -> AttendanceOut:
    record = await service.check_out(
        db, ctx=ctx, record_id=record_id, note=payload.note if payload else None, meta=meta
    )
    member = await get_member(db, ctx=ctx, member_id=record.member_id)
    return attendance_out(record, member)


# --- Reading ------------------------------------------------------------------------------------


@router.get(
    "/attendance/current",
    response_model=list[AttendanceOut],
    responses=error_responses(401, 403, 404),
    summary="Members currently checked in",
)
async def current(ctx: AttendanceReader, db: DbSession) -> list[AttendanceOut]:
    return [attendance_out(r, m) for r, m in await service.current_visitors(db, ctx=ctx)]


@router.get(
    "/attendance/today",
    response_model=TodayOverview,
    responses=error_responses(401, 403, 404),
    summary="Today's visits, unique visitors, current occupancy and scan outcomes",
)
async def today(ctx: AttendanceReader, db: DbSession) -> TodayOverview:
    return TodayOverview(**await attendance_analytics.today_overview(db, ctx=ctx))


@router.get(
    "/attendance",
    response_model=Page[AttendanceOut],
    responses=error_responses(401, 403, 404, 422),
    summary="Attendance history (search by member name/code, filter by date, status, method)",
)
async def list_attendance(
    ctx: AttendanceReader,
    db: DbSession,
    page: PaginationDep,
    q: str | None = None,
    member_id: uuid.UUID | None = None,
    status_filter: StatusQuery = None,
    method: AttendanceMethod | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    include_voided: bool = False,
    sort: Sort = "-check_in_at",
) -> Page[AttendanceOut]:
    query = _query(
        ctx,
        q=q,
        member_id=member_id,
        status_filter=status_filter,
        method=method,
        date_from=date_from,
        date_to=date_to,
        include_voided=include_voided,
        sort=sort,
        limit=page.limit,
        offset=page.offset,
    )
    rows, total = await service.list_attendance(db, ctx=ctx, query=query)
    return Page[AttendanceOut](
        items=[attendance_out(r, m) for r, m in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get(
    "/attendance/export.csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}, **error_responses(401, 403, 404, 422)},
    summary="Attendance history as CSV (same filters as the list)",
)
async def export_csv(
    ctx: AttendanceReports,
    db: DbSession,
    q: str | None = None,
    member_id: uuid.UUID | None = None,
    status_filter: StatusQuery = None,
    method: AttendanceMethod | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    include_voided: bool = False,
) -> Response:
    query = _query(
        ctx,
        q=q,
        member_id=member_id,
        status_filter=status_filter,
        method=method,
        date_from=date_from,
        date_to=date_to,
        include_voided=include_voided,
        sort="-check_in_at",
        limit=service.CSV_LIMIT,
        offset=0,
    )
    body = await service.attendance_csv(db, ctx=ctx, query=query)
    stamp = gym_today(ctx.gym)
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="attendance_{stamp}.csv"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get(
    "/attendance/analytics",
    response_model=AttendanceAnalytics,
    responses=error_responses(401, 403, 404, 422),
    summary="Attendance trends, peak hours, weekdays, declining and inactive members",
)
async def analytics(
    ctx: AttendanceReports,
    db: DbSession,
    date_from: date | None = None,
    date_to: date | None = None,
) -> AttendanceAnalytics:
    start, end = _range(ctx, date_from, date_to, default_days=30)
    return AttendanceAnalytics(
        **await attendance_analytics.analytics(db, ctx=ctx, date_from=start, date_to=end)
    )


@router.get(
    "/attendance/{record_id}",
    response_model=AttendanceDetailOut,
    responses=error_responses(401, 403, 404),
    summary="One visit with its full change history",
)
async def get_record(
    record_id: uuid.UUID, ctx: AttendanceReader, db: DbSession
) -> AttendanceDetailOut:
    record, member, events = await service.get_record(db, ctx=ctx, record_id=record_id)
    return AttendanceDetailOut(
        **attendance_out(record, member).model_dump(),
        events=[_event_out(e) for e in events],
    )


def _event_out(e: AttendanceEvent) -> AttendanceEventOut:
    return AttendanceEventOut(
        action=e.action,
        actor_user_id=e.actor_user_id,
        reason=e.reason,
        previous=e.previous,
        changes=e.changes,
        occurred_at=e.occurred_at,
    )


@router.patch(
    "/attendance/{record_id}",
    response_model=AttendanceOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Correct check-in/out times (reason required; history kept)",
)
async def correct(
    record_id: uuid.UUID,
    payload: CorrectionRequest,
    ctx: AttendanceManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> AttendanceOut:
    record = await service.correct_record(
        db,
        ctx=ctx,
        record_id=record_id,
        check_in_at=payload.check_in_at,
        check_out_at=payload.check_out_at,
        reason=payload.reason,
        meta=meta,
    )
    member = await get_member(db, ctx=ctx, member_id=record.member_id)
    return attendance_out(record, member)


@router.post(
    "/attendance/{record_id}/void",
    response_model=AttendanceOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Void a visit recorded in error (reason required; the record is kept)",
)
async def void(
    record_id: uuid.UUID,
    payload: VoidRequest,
    ctx: AttendanceManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> AttendanceOut:
    record = await service.void_record(
        db, ctx=ctx, record_id=record_id, reason=payload.reason, meta=meta
    )
    member = await get_member(db, ctx=ctx, member_id=record.member_id)
    return attendance_out(record, member)


# --- Per member ---------------------------------------------------------------------------------


@router.get(
    "/members/{member_id}/attendance/summary",
    response_model=MemberAttendanceSummary,
    responses=error_responses(401, 403, 404),
    summary="A member's total visits, last visit and weekly trend",
)
async def member_attendance_summary(
    member_id: uuid.UUID, ctx: AttendanceReader, db: DbSession
) -> MemberAttendanceSummary:
    member = await get_member(db, ctx=ctx, member_id=member_id)
    return MemberAttendanceSummary(**await service.member_summary(db, ctx=ctx, member_id=member.id))


@router.get(
    "/members/{member_id}/eligibility",
    response_model=EligibilityOut,
    responses=error_responses(401, 403, 404),
    summary="Would this member be allowed to check in right now?",
)
async def member_eligibility(
    member_id: uuid.UUID, ctx: AttendanceDesk, db: DbSession
) -> EligibilityOut:
    member = await get_member(db, ctx=ctx, member_id=member_id)
    return eligibility_out(await service.evaluate_eligibility(db, ctx=ctx, member=member))


@router.get(
    "/members/{member_id}/app-access",
    response_model=MemberAppAccessOut,
    responses=error_responses(401, 403, 404),
    summary="Does the member have a member-app login or a pending invitation?",
)
async def app_access(member_id: uuid.UUID, ctx: MembersReader, db: DbSession) -> MemberAppAccessOut:
    member, login, pending = await member_access.access_status(db, ctx=ctx, member_id=member_id)
    email = None
    if login is not None:
        email = await db.scalar(select(User.email).where(User.id == login.user_id))
    return MemberAppAccessOut(
        member_id=member.id,
        has_login=login is not None,
        login_email=email,
        invitation_pending=pending is not None,
        invitation_expires_at=pending.expires_at if pending else None,
    )


@router.post(
    "/members/{member_id}/app-access",
    status_code=status.HTTP_201_CREATED,
    response_model=MemberAppInviteOut,
    responses=error_responses(401, 403, 404, 409, 422, 429),
    summary="Invite the member (by their email) to the member app",
)
async def invite_to_app(
    member_id: uuid.UUID,
    ctx: MembersEditor,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
    email_sender: EmailSenderDep,
    background_tasks: BackgroundTasks,
) -> MemberAppInviteOut:
    await limiter.hit(
        "invitation-create", str(ctx.user.id), settings.rate_limit("invitation_create")
    )
    invitation, raw_token, _ = await member_access.invite_member(
        db, ctx=ctx, member_id=member_id, settings=settings, meta=meta
    )
    invite_url = f"{settings.web_app_url}/invite?token={raw_token}"
    delivery: Literal["queued", "disabled"] = "disabled"
    if email_sender is not None:
        message = build_invitation_email(
            to=invitation.email,
            gym_name=ctx.gym.name,
            inviter_name=ctx.user.full_name,
            role="member (member app: check-in QR code and visit history)",
            invite_url=invite_url,
            expires_at=invitation.expires_at,
        )
        background_tasks.add_task(send_email_safely, email_sender, message)
        delivery = "queued"
    return MemberAppInviteOut(
        invite_url=invite_url,
        email=invitation.email,
        email_delivery=delivery,
        expires_at=invitation.expires_at,
    )


@router.delete(
    "/members/{member_id}/app-access",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401, 403, 404),
    summary="Remove the member's app login and cancel pending invitations",
)
async def revoke_app_access(
    member_id: uuid.UUID, ctx: MembersEditor, db: DbSession, meta: RequestMetaDep
) -> Response:
    await member_access.revoke_access(db, ctx=ctx, member_id=member_id, meta=meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Member self-service (member-app logins) ----------------------------------------------------


@router.post(
    "/me/attendance-qr",
    response_model=QrCredentialOut,
    responses=error_responses(401, 403, 404, 429),
    summary="Issue my check-in QR code (single use, expires in about 45 seconds)",
)
async def my_qr(
    ctx: SelfAttendance, db: DbSession, settings: SettingsDep, limiter: RateLimiterDep
) -> QrCredentialOut:
    await limiter.hit("qr-issue", str(ctx.user.id), settings.rate_limit("qr_issue"))
    member = await service.self_member(db, ctx)
    issued = await service.issue_qr(
        db, ctx=ctx, member=member, ttl_seconds=settings.attendance_qr_ttl_seconds
    )
    return QrCredentialOut(
        payload=issued.payload,
        expires_at=issued.expires_at,
        ttl_seconds=issued.ttl_seconds,
        server_time=utcnow(),
    )


@router.get(
    "/me/eligibility",
    response_model=EligibilityOut,
    responses=error_responses(401, 403, 404),
    summary="Can I check in right now? (membership status, visits left)",
)
async def my_eligibility(ctx: SelfAttendance, db: DbSession) -> EligibilityOut:
    member = await service.self_member(db, ctx)
    return eligibility_out(await service.evaluate_eligibility(db, ctx=ctx, member=member))


@router.get(
    "/me/attendance",
    response_model=Page[AttendanceOut],
    responses=error_responses(401, 403, 404),
    summary="My visits",
)
async def my_attendance(
    ctx: SelfAttendance, db: DbSession, page: PaginationDep
) -> Page[AttendanceOut]:
    member = await service.self_member(db, ctx)
    rows, total = await service.list_attendance(
        db,
        ctx=ctx,
        query=AttendanceQuery(member_id=member.id, limit=page.limit, offset=page.offset),
    )
    return Page[AttendanceOut](
        items=[member_view(attendance_out(r, m)) for r, m in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


def member_view(out: AttendanceOut) -> AttendanceOut:
    """What a member sees of their own visits: times, duration, method and status - not
    which staff account acted or staff-written reasons."""
    return out.model_copy(
        update={
            "note": None,
            "checked_in_by_user_id": None,
            "checked_out_by_user_id": None,
            "correction_reason": None,
            "void_reason": None,
            "subscription_id": None,
        }
    )


@router.get(
    "/me/attendance/summary",
    response_model=MemberAttendanceSummary,
    responses=error_responses(401, 403, 404),
    summary="My visit statistics",
)
async def my_attendance_summary(ctx: SelfAttendance, db: DbSession) -> MemberAttendanceSummary:
    member = await service.self_member(db, ctx)
    return MemberAttendanceSummary(**await service.member_summary(db, ctx=ctx, member_id=member.id))
