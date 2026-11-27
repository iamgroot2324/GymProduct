"""Convert ORM rows into response schemas (keeps routers thin and output consistent)."""

from __future__ import annotations

from datetime import datetime

from app.core.rbac import GymRole, permissions_for
from app.models import (
    AuditLog,
    Gym,
    GymMembership,
    GymStatus,
    MembershipStatus,
    StaffInvitation,
    User,
)
from app.schemas.audit import AuditActorOut, AuditLogOut
from app.schemas.auth import TokenResponse, UserOut
from app.schemas.gym import GymSummary, MembershipOut
from app.schemas.invitation import InvitationOut, InviterOut
from app.schemas.staff import StaffMemberOut, StaffUser
from app.services.auth import IssuedTokens


def membership_out(membership: GymMembership, gym: Gym) -> MembershipOut:
    usable = membership.status == MembershipStatus.ACTIVE and gym.status == GymStatus.ACTIVE
    return MembershipOut(
        id=membership.id,
        role=GymRole(membership.role),
        status=MembershipStatus(membership.status),
        permissions=sorted(permissions_for(membership.role)) if usable else [],
        gym=GymSummary.model_validate(gym),
    )


def token_response(
    user: User, tokens: IssuedTokens, *, now: datetime, include_refresh_token: bool
) -> TokenResponse:
    return TokenResponse(
        access_token=tokens.access_token,
        expires_in=max(0, int((tokens.access_token_expires_at - now).total_seconds())),
        access_token_expires_at=tokens.access_token_expires_at,
        refresh_token=tokens.refresh_token if include_refresh_token else None,
        refresh_token_expires_at=tokens.refresh_token_expires_at,
        user=UserOut.model_validate(user),
    )


def invitation_out(
    invitation: StaffInvitation, inviter: User | None, *, now: datetime
) -> InvitationOut:
    return InvitationOut(
        id=invitation.id,
        email=invitation.email,
        role=GymRole(invitation.role),
        status=invitation.effective_status(now),
        expires_at=invitation.expires_at,
        created_at=invitation.created_at,
        invited_by=InviterOut(id=inviter.id, full_name=inviter.full_name) if inviter else None,
        accepted_at=invitation.accepted_at,
        revoked_at=invitation.revoked_at,
    )


def staff_member_out(membership: GymMembership, user: User) -> StaffMemberOut:
    return StaffMemberOut(
        id=membership.id,
        user=StaffUser.model_validate(user),
        role=GymRole(membership.role),
        status=MembershipStatus(membership.status),
        invited_by_user_id=membership.invited_by_user_id,
        joined_at=membership.created_at,
    )


def audit_log_out(entry: AuditLog, actor: User | None) -> AuditLogOut:
    return AuditLogOut(
        id=entry.id,
        occurred_at=entry.occurred_at,
        action=entry.action,
        actor=AuditActorOut(id=actor.id, full_name=actor.full_name) if actor else None,
        target_type=entry.target_type,
        target_id=entry.target_id,
        details=entry.details,
    )
