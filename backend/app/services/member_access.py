"""Member-app access: link a gym member to a user login so they can use their own QR code.

Staff (members:update) invite a member by the email address on their member record. The
invitation reuses the staff-invitation machinery (256-bit token, only its digest stored,
expiry, email must match on accept) with role "member" and the member's id. Accepting it
creates a `member` role membership linked to that member record, which only grants
`self:attendance` (their own QR code, eligibility and visits).
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.context import RequestMeta
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.core.rbac import GymRole
from app.core.security import generate_opaque_token, hash_opaque_token
from app.db.base import utcnow
from app.db.errors import violates_constraint
from app.models import (
    AuditAction,
    GymMembership,
    InvitationStatus,
    Member,
    MemberStatus,
    StaffInvitation,
    User,
)
from app.services.audit import record_audit_event
from app.services.members import get_member
from app.services.tenancy import GymContext


async def access_status(
    db: AsyncSession, *, ctx: GymContext, member_id: uuid.UUID
) -> tuple[Member, GymMembership | None, StaffInvitation | None]:
    member = await get_member(db, ctx=ctx, member_id=member_id)
    login = await db.scalar(
        select(GymMembership).where(
            GymMembership.gym_id == ctx.gym.id, GymMembership.member_id == member.id
        )
    )
    now = utcnow()
    pending = await db.scalar(
        select(StaffInvitation).where(
            StaffInvitation.gym_id == ctx.gym.id,
            StaffInvitation.member_id == member.id,
            StaffInvitation.status == InvitationStatus.PENDING.value,
            StaffInvitation.expires_at > now,
        )
    )
    return member, login, pending


async def invite_member(
    db: AsyncSession,
    *,
    ctx: GymContext,
    member_id: uuid.UUID,
    settings: Settings,
    meta: RequestMeta,
) -> tuple[StaffInvitation, str, Member]:
    member, login, _ = await access_status(db, ctx=ctx, member_id=member_id)
    if member.status != MemberStatus.ACTIVE.value:
        raise ConflictError(
            "Only active members can be given app access.", code="member_not_active"
        )
    if not member.email:
        raise UnprocessableError(
            "Add an email address to the member first; the invitation is sent to it.",
            code="member_email_required",
        )
    if login is not None:
        raise ConflictError("This member already has app access.", code="member_already_linked")
    email = member.email.lower()
    taken = await db.scalar(
        select(GymMembership.id)
        .join(User, User.id == GymMembership.user_id)
        .where(GymMembership.gym_id == ctx.gym.id, User.email == email)
    )
    if taken is not None:
        raise ConflictError(
            "This email address already belongs to an account in this gym.",
            code="already_member",
        )
    now = utcnow()
    # Replace any earlier invitation for this member (or stale one for this email).
    await db.execute(
        update(StaffInvitation)
        .where(
            StaffInvitation.gym_id == ctx.gym.id,
            StaffInvitation.email == email,
            StaffInvitation.status == InvitationStatus.PENDING.value,
            StaffInvitation.role == GymRole.MEMBER.value,
        )
        .values(
            status=InvitationStatus.REVOKED.value, revoked_at=now, revoked_by_user_id=ctx.user.id
        )
    )
    raw_token = generate_opaque_token()
    invitation = StaffInvitation(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        email=email,
        role=GymRole.MEMBER.value,
        member_id=member.id,
        token_hash=hash_opaque_token(raw_token),
        status=InvitationStatus.PENDING.value,
        invited_by_user_id=ctx.user.id,
        created_at=now,
        updated_at=now,
        expires_at=now + timedelta(hours=settings.invitation_ttl_hours),
    )
    db.add(invitation)
    record_audit_event(
        db,
        action=AuditAction.MEMBER_APP_INVITED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="member",
        target_id=member.id,
        details={"invitation_id": str(invitation.id)},
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if violates_constraint(exc, "uq_staff_invitations_gym_id_email_pending"):
            raise ConflictError(
                "A staff invitation is already pending for this email address.",
                code="invitation_already_pending",
            ) from exc
        raise
    return invitation, raw_token, member


async def revoke_access(
    db: AsyncSession, *, ctx: GymContext, member_id: uuid.UUID, meta: RequestMeta
) -> None:
    """Remove the member's app login (their user account stays) and pending invitations."""
    member, login, _ = await access_status(db, ctx=ctx, member_id=member_id)
    now = utcnow()
    await db.execute(
        update(StaffInvitation)
        .where(
            StaffInvitation.gym_id == ctx.gym.id,
            StaffInvitation.member_id == member.id,
            StaffInvitation.status == InvitationStatus.PENDING.value,
        )
        .values(
            status=InvitationStatus.REVOKED.value, revoked_at=now, revoked_by_user_id=ctx.user.id
        )
    )
    if login is not None:
        await db.delete(login)
    record_audit_event(
        db,
        action=AuditAction.MEMBER_APP_ACCESS_REVOKED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="member",
        target_id=member.id,
        details={"had_login": login is not None},
    )
    await db.commit()


async def ensure_member_linkable(db: AsyncSession, invitation: StaffInvitation) -> None:
    """Called while accepting a member invitation (tenant context = invitation's gym)."""
    member = await db.scalar(
        select(Member).where(Member.id == invitation.member_id, Member.gym_id == invitation.gym_id)
    )
    if member is None or member.status != MemberStatus.ACTIVE.value:
        raise NotFoundError(
            "This membership is no longer available. Ask the gym for a new invitation.",
            code="member_not_found",
        )
    linked = await db.scalar(
        select(GymMembership.id).where(
            GymMembership.gym_id == invitation.gym_id, GymMembership.member_id == member.id
        )
    )
    if linked is not None:
        raise ConflictError("This member already has app access.", code="member_already_linked")
