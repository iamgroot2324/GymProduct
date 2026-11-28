"""Staff management inside one gym. Every query is filtered by the gym resolved from the
caller's membership (`GymContext`), and the role hierarchy in `app.core.rbac` decides who
may change whom."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.rbac import GymRole, can_manage
from app.models import AuditAction, EmploymentStatus, GymMembership, MembershipStatus, User
from app.services import trainers
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext


async def list_staff(
    db: AsyncSession, *, gym_id: uuid.UUID, limit: int, offset: int
) -> tuple[list[tuple[GymMembership, User]], int]:
    total = await db.scalar(
        select(func.count()).select_from(GymMembership).where(GymMembership.gym_id == gym_id)
    )
    rows = (
        await db.execute(
            select(GymMembership, User)
            .join(User, User.id == GymMembership.user_id)
            .where(GymMembership.gym_id == gym_id)
            .order_by(GymMembership.created_at, GymMembership.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return list(rows), int(total or 0)


async def _load_manageable_target(
    db: AsyncSession, ctx: GymContext, membership_id: uuid.UUID
) -> tuple[GymMembership, User]:
    row = (
        await db.execute(
            select(GymMembership, User)
            .join(User, User.id == GymMembership.user_id)
            # Scoped to the caller's gym: an id from another gym is simply "not found".
            .where(GymMembership.id == membership_id, GymMembership.gym_id == ctx.gym.id)
            .with_for_update(of=GymMembership)
        )
    ).first()
    if row is None:
        raise NotFoundError("Staff member not found.", code="staff_member_not_found")
    target, user = row
    if target.user_id == ctx.user.id:
        raise PermissionDeniedError(
            "You cannot change your own role or access.", code="cannot_modify_self"
        )
    if not can_manage(ctx.role, target.role):
        raise PermissionDeniedError(
            f"A {ctx.role.value} cannot manage a {target.role}.", code="role_hierarchy_violation"
        )
    return target, user


async def update_staff_member(
    db: AsyncSession,
    *,
    ctx: GymContext,
    membership_id: uuid.UUID,
    role: str | None,
    status: str | None,
    meta: RequestMeta,
) -> tuple[GymMembership, User]:
    target, user = await _load_manageable_target(db, ctx, membership_id)
    changes: dict[str, Any] = {}
    # A trainer login linked to a trainer profile follows the profile (Milestone 5): the
    # profile's employment status decides whether the trainer may sign in and be booked.
    profile = await trainers.linked_profile(db, target.id)
    profile_changed = False
    if profile is not None:
        active_profile = profile.employment_status == EmploymentStatus.ACTIVE.value
        if role is not None and role != target.role:
            if active_profile:
                raise ConflictError(
                    "This login belongs to an active trainer profile. Deactivate the trainer "
                    "profile before changing the role.",
                    code="trainer_profile_linked",
                )
            profile.membership_id = None  # an inactive profile simply loses its login
            profile_changed = True
        if (
            status == MembershipStatus.ACTIVE.value
            and status != target.status
            and not active_profile
        ):
            raise ConflictError(
                f"This trainer is {profile.employment_status}. Reactivate them from their "
                "trainer profile; the login is restored with it.",
                code="trainer_profile_not_active",
            )
        if status == MembershipStatus.SUSPENDED.value and active_profile:
            await trainers.apply_status(
                db,
                ctx=ctx,
                trainer=profile,
                status=EmploymentStatus.SUSPENDED,
                reason="Login suspended from the staff page",
                meta=meta,
            )
            profile_changed = True
    if role is not None and role != target.role:
        if not can_manage(ctx.role, GymRole(role)):
            raise PermissionDeniedError(
                f"A {ctx.role.value} cannot assign the {role} role.",
                code="role_hierarchy_violation",
            )
        changes["role"] = {"from": target.role, "to": role}
        target.role = role
    if status is not None and status != target.status:
        changes["status"] = {"from": target.status, "to": status}
        target.status = status
    elif profile_changed:  # apply_status already suspended the login with the profile
        changes["status"] = {"from": MembershipStatus.ACTIVE.value, "to": target.status}
    if changes:
        record_audit_event(
            db,
            action=AuditAction.STAFF_UPDATED,
            meta=meta,
            actor_user_id=ctx.user.id,
            gym_id=ctx.gym.id,
            target_type="gym_membership",
            target_id=target.id,
            details={"user_id": str(target.user_id), "changes": changes},
        )
        await db.commit()
    return target, user


async def remove_staff_member(
    db: AsyncSession, *, ctx: GymContext, membership_id: uuid.UUID, meta: RequestMeta
) -> None:
    target, _ = await _load_manageable_target(db, ctx, membership_id)
    profile = await trainers.linked_profile(db, target.id)
    if profile is not None:
        # Removing the login ends the trainer's work here: no bookings without an account.
        if profile.employment_status != EmploymentStatus.INACTIVE.value:
            await trainers.apply_status(
                db,
                ctx=ctx,
                trainer=profile,
                status=EmploymentStatus.INACTIVE,
                reason="Removed from staff",
                meta=meta,
            )
        profile.membership_id = None
    record_audit_event(
        db,
        action=AuditAction.STAFF_REMOVED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="gym_membership",
        target_id=target.id,
        details={"user_id": str(target.user_id), "role": target.role},
    )
    await db.delete(target)
    await db.commit()
