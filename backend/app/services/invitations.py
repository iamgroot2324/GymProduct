"""Staff invitations: create, list, revoke (gym-scoped) and preview/accept (by token).

Invitation tokens are 256-bit secrets; only their SHA-256 digest is stored. Accepting
requires both the token and being signed in with the invited email address, so a
forwarded or leaked link cannot be used by a different account.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.context import RequestMeta
from app.core.errors import ConflictError, GoneError, NotFoundError, PermissionDeniedError
from app.core.rbac import GymRole, can_manage
from app.core.security import generate_opaque_token, hash_opaque_token
from app.db.base import utcnow
from app.db.errors import violates_constraint
from app.db.session import set_rls_context
from app.models import (
    AuditAction,
    Gym,
    GymMembership,
    GymStatus,
    InvitationStatus,
    MembershipStatus,
    StaffInvitation,
    User,
)
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext


async def create_invitation(
    db: AsyncSession,
    *,
    ctx: GymContext,
    email: str,
    role: str,
    meta: RequestMeta,
    settings: Settings,
) -> tuple[StaffInvitation, str]:
    """Create a pending invitation. Returns the row and the raw token (shown once)."""
    target_role = GymRole(role)
    if not can_manage(ctx.role, target_role):
        raise PermissionDeniedError(
            f"A {ctx.role.value} cannot invite a {target_role.value}.",
            code="role_hierarchy_violation",
        )

    already_member = await db.scalar(
        select(GymMembership.id)
        .join(User, User.id == GymMembership.user_id)
        .where(GymMembership.gym_id == ctx.gym.id, User.email == email)
    )
    if already_member is not None:
        raise ConflictError("This person is already a member of this gym.", code="already_member")

    now = utcnow()
    # Lazily mark stale pending invitations as expired so they don't block a new one.
    await db.execute(
        update(StaffInvitation)
        .where(
            StaffInvitation.gym_id == ctx.gym.id,
            StaffInvitation.email == email,
            StaffInvitation.status == InvitationStatus.PENDING.value,
            StaffInvitation.expires_at <= now,
        )
        .values(status=InvitationStatus.EXPIRED.value, updated_at=now)
    )
    pending_conflict = ConflictError(
        "A pending invitation already exists for this email. Revoke it to send a new one.",
        code="invitation_already_pending",
    )
    pending = await db.scalar(
        select(StaffInvitation.id).where(
            StaffInvitation.gym_id == ctx.gym.id,
            StaffInvitation.email == email,
            StaffInvitation.status == InvitationStatus.PENDING.value,
        )
    )
    if pending is not None:
        raise pending_conflict

    raw_token = generate_opaque_token()
    invitation = StaffInvitation(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        email=email,
        role=target_role.value,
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
        action=AuditAction.STAFF_INVITED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="staff_invitation",
        target_id=invitation.id,
        details={"email": email, "role": target_role.value},
    )
    try:
        await db.commit()
    except IntegrityError as exc:  # concurrent invitation for the same email
        await db.rollback()
        if violates_constraint(exc, "uq_staff_invitations_gym_id_email_pending"):
            raise pending_conflict from exc
        raise
    return invitation, raw_token


async def list_invitations(
    db: AsyncSession,
    *,
    gym_id: uuid.UUID,
    status: InvitationStatus | None,
    limit: int,
    offset: int,
    now: datetime,
) -> tuple[list[tuple[StaffInvitation, User | None]], int]:
    conditions = [StaffInvitation.gym_id == gym_id, StaffInvitation.role != GymRole.MEMBER.value]
    pending = StaffInvitation.status == InvitationStatus.PENDING.value
    if status is InvitationStatus.PENDING:
        conditions += [pending, StaffInvitation.expires_at > now]
    elif status is InvitationStatus.EXPIRED:
        conditions.append(
            or_(
                StaffInvitation.status == InvitationStatus.EXPIRED.value,
                and_(pending, StaffInvitation.expires_at <= now),
            )
        )
    elif status is not None:
        conditions.append(StaffInvitation.status == status.value)

    total = await db.scalar(select(func.count()).select_from(StaffInvitation).where(*conditions))
    rows = (
        await db.execute(
            select(StaffInvitation, User)
            .outerjoin(User, User.id == StaffInvitation.invited_by_user_id)
            .where(*conditions)
            .order_by(StaffInvitation.created_at.desc(), StaffInvitation.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return list(rows), int(total or 0)


async def revoke_invitation(
    db: AsyncSession, *, ctx: GymContext, invitation_id: uuid.UUID, meta: RequestMeta
) -> tuple[StaffInvitation, User | None]:
    invitation = await db.scalar(
        select(StaffInvitation)
        .where(StaffInvitation.id == invitation_id, StaffInvitation.gym_id == ctx.gym.id)
        .with_for_update()
    )
    if invitation is None:
        raise NotFoundError("Invitation not found.", code="invitation_not_found")
    if not can_manage(ctx.role, invitation.role):
        raise PermissionDeniedError(
            f"A {ctx.role.value} cannot revoke an invitation for a {invitation.role}.",
            code="role_hierarchy_violation",
        )
    now = utcnow()
    current = invitation.effective_status(now)
    if current is not InvitationStatus.PENDING:
        raise ConflictError(
            f"Only pending invitations can be revoked; this one is {current.value}.",
            code="invitation_not_pending",
        )
    invitation.status = InvitationStatus.REVOKED.value
    invitation.revoked_at = now
    invitation.revoked_by_user_id = ctx.user.id
    record_audit_event(
        db,
        action=AuditAction.STAFF_INVITATION_REVOKED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="staff_invitation",
        target_id=invitation.id,
        details={"email": invitation.email, "role": invitation.role},
    )
    await db.commit()
    inviter = (
        await db.get(User, invitation.invited_by_user_id) if invitation.invited_by_user_id else None
    )
    return invitation, inviter


async def _find_by_token(db: AsyncSession, raw_token: str) -> StaffInvitation:
    token_hash = hash_opaque_token(raw_token)
    # RLS exposes an invitation outside a tenant context only to a caller presenting its
    # token; the tenant context is then derived from the invitation itself.
    await set_rls_context(db, invitation_token_hash=token_hash)
    invitation = await db.scalar(
        select(StaffInvitation).where(StaffInvitation.token_hash == token_hash)
    )
    if invitation is None:
        raise NotFoundError("This invitation link is invalid.", code="invitation_not_found")
    await set_rls_context(db, gym_id=invitation.gym_id)
    return invitation


async def preview_invitation(
    db: AsyncSession, *, raw_token: str
) -> tuple[StaffInvitation, Gym, User | None]:
    invitation = await _find_by_token(db, raw_token)
    gym = await db.get(Gym, invitation.gym_id)
    if gym is None:  # pragma: no cover - guaranteed by the foreign key
        raise NotFoundError("This invitation link is invalid.", code="invitation_not_found")
    inviter = (
        await db.get(User, invitation.invited_by_user_id) if invitation.invited_by_user_id else None
    )
    return invitation, gym, inviter


async def accept_invitation(
    db: AsyncSession, *, user: User, raw_token: str, meta: RequestMeta
) -> tuple[GymMembership, Gym]:
    found = await _find_by_token(db, raw_token)
    # Lock and re-read the row so two concurrent accepts cannot both succeed.
    invitation = await db.scalar(
        select(StaffInvitation)
        .where(StaffInvitation.id == found.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if invitation is None:  # pragma: no cover - row existed a moment ago
        raise NotFoundError("This invitation link is invalid.", code="invitation_not_found")

    now = utcnow()
    current = invitation.effective_status(now)
    if current is InvitationStatus.EXPIRED:
        if invitation.status == InvitationStatus.PENDING.value:
            invitation.status = InvitationStatus.EXPIRED.value
            await db.commit()
        raise GoneError(
            "This invitation has expired. Ask the gym to send a new one.", code="invitation_expired"
        )
    if current is InvitationStatus.REVOKED:
        raise GoneError("This invitation has been revoked.", code="invitation_revoked")
    if current is InvitationStatus.ACCEPTED:
        raise GoneError(
            "This invitation has already been accepted.", code="invitation_already_accepted"
        )
    if invitation.email != user.email:
        raise PermissionDeniedError(
            "This invitation was sent to a different email address. "
            "Sign in with the invited email to accept it.",
            code="invitation_email_mismatch",
        )

    if invitation.role == GymRole.MEMBER.value:
        from app.services.member_access import ensure_member_linkable

        await ensure_member_linkable(db, invitation)
    gym = await db.get(Gym, invitation.gym_id)
    if gym is None or gym.status != GymStatus.ACTIVE:
        raise PermissionDeniedError(
            "This gym is not accepting new staff right now.", code="gym_suspended"
        )
    already_member = ConflictError("You are already a member of this gym.", code="already_member")
    existing = await db.scalar(
        select(GymMembership.id).where(
            GymMembership.gym_id == gym.id, GymMembership.user_id == user.id
        )
    )
    if existing is not None:
        raise already_member

    membership = GymMembership(
        id=uuid.uuid4(),
        gym_id=gym.id,
        user_id=user.id,
        role=invitation.role,
        status=MembershipStatus.ACTIVE.value,
        invited_by_user_id=invitation.invited_by_user_id,
        member_id=invitation.member_id,
    )
    db.add(membership)
    if invitation.role == GymRole.TRAINER.value:
        from app.services.trainers import link_accepted_invitation

        await db.flush()  # the trainer profile references the new membership
        await link_accepted_invitation(db, invitation=invitation, membership=membership, meta=meta)
    invitation.status = InvitationStatus.ACCEPTED.value
    invitation.accepted_at = now
    invitation.accepted_by_user_id = user.id
    record_audit_event(
        db,
        action=AuditAction.MEMBER_APP_LINKED
        if invitation.role == GymRole.MEMBER.value
        else AuditAction.STAFF_INVITATION_ACCEPTED,
        meta=meta,
        actor_user_id=user.id,
        gym_id=gym.id,
        target_type="staff_invitation",
        target_id=invitation.id,
        details={"role": invitation.role, "membership_id": str(membership.id)},
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if violates_constraint(exc, "uq_gym_memberships_gym_id_user_id"):
            raise already_member from exc
        if violates_constraint(exc, "uq_gym_memberships_gym_id_member_id"):
            raise ConflictError(
                "This member already has app access.", code="member_already_linked"
            ) from exc
        raise
    return membership, gym
