"""Owner onboarding: create the organization, its first gym and the owner membership
in one transaction."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.core.errors import ConflictError
from app.core.rbac import GymRole
from app.db.errors import violates_constraint
from app.db.session import set_rls_context
from app.models import AuditAction, Gym, GymMembership, MembershipStatus, Organization, User
from app.schemas.gym import GymCreate
from app.services.audit import record_audit_event


async def get_owned_organization(db: AsyncSession, *, user: User) -> Organization | None:
    return await db.scalar(select(Organization).where(Organization.owner_user_id == user.id))


async def onboard_owner(
    db: AsyncSession,
    *,
    user: User,
    organization_name: str,
    gym_data: GymCreate,
    meta: RequestMeta,
) -> tuple[Organization, Gym, GymMembership]:
    already_onboarded = ConflictError(
        "You have already created an organization. Manage your gym from the dashboard.",
        code="organization_already_exists",
    )
    if await get_owned_organization(db, user=user) is not None:
        raise already_onboarded

    organization = Organization(id=uuid.uuid4(), name=organization_name, owner_user_id=user.id)
    gym = Gym(id=uuid.uuid4(), organization_id=organization.id, **gym_data.model_dump())
    membership = GymMembership(
        id=uuid.uuid4(),
        gym_id=gym.id,
        user_id=user.id,
        role=GymRole.OWNER.value,
        status=MembershipStatus.ACTIVE.value,
    )
    # The new gym becomes the RLS tenant context so the inserts pass the policies.
    await set_rls_context(db, gym_id=gym.id)
    db.add_all([organization, gym, membership])
    record_audit_event(
        db,
        action=AuditAction.ORGANIZATION_CREATED,
        meta=meta,
        actor_user_id=user.id,
        gym_id=gym.id,
        target_type="organization",
        target_id=organization.id,
        details={"name": organization.name},
    )
    record_audit_event(
        db,
        action=AuditAction.GYM_CREATED,
        meta=meta,
        actor_user_id=user.id,
        gym_id=gym.id,
        target_type="gym",
        target_id=gym.id,
        details={"name": gym.name},
    )
    try:
        await db.commit()
    except IntegrityError as exc:  # concurrent onboarding by the same user
        await db.rollback()
        if violates_constraint(exc, "uq_organizations_owner_user_id"):
            raise already_onboarded from exc
        raise
    return organization, gym, membership
