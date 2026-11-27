"""Tenant resolution: turn (authenticated user, requested gym id) into a verified context.

The gym id in a URL is only a *selector*. Access is granted solely by an active
`GymMembership` row for the authenticated user; role and permissions come from that row.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, PermissionDeniedError
from app.core.rbac import GymRole, Permission, permissions_for
from app.db.session import set_rls_context
from app.models import Gym, GymMembership, GymStatus, MembershipStatus, User


@dataclass(frozen=True, slots=True)
class GymContext:
    user: User
    gym: Gym
    membership: GymMembership

    @property
    def role(self) -> GymRole:
        return GymRole(self.membership.role)

    @property
    def permissions(self) -> frozenset[Permission]:
        return permissions_for(self.role)


async def resolve_gym_context(db: AsyncSession, *, user: User, gym_id: uuid.UUID) -> GymContext:
    row = (
        await db.execute(
            select(GymMembership, Gym)
            .join(Gym, Gym.id == GymMembership.gym_id)
            .where(GymMembership.gym_id == gym_id, GymMembership.user_id == user.id)
        )
    ).first()
    if row is None:
        # Identical response whether the gym does not exist or belongs to another tenant,
        # so gym ids cannot be probed.
        raise NotFoundError("Gym not found.", code="gym_not_found")
    membership, gym = row
    if membership.status != MembershipStatus.ACTIVE:
        raise PermissionDeniedError(
            "Your access to this gym has been suspended.", code="membership_suspended"
        )
    if gym.status != GymStatus.ACTIVE:
        raise PermissionDeniedError("This gym is currently suspended.", code="gym_suspended")
    # Database-level guard: from here on RLS only exposes this gym's rows.
    await set_rls_context(db, gym_id=gym.id)
    return GymContext(user=user, gym=gym, membership=membership)
