"""Roles, permissions and role-hierarchy rules for gym-scoped authorization.

A user's role is stored per gym on `GymMembership`; it is never taken from the client
or from token claims. Endpoints declare the permission they need and the role → permission
mapping below decides. Keep this module free of I/O so it is trivially unit-testable.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum


class GymRole(StrEnum):
    OWNER = "owner"
    MANAGER = "manager"
    RECEPTIONIST = "receptionist"
    TRAINER = "trainer"
    # Reserved for gym customers using the member app (member management milestone).
    MEMBER = "member"


class Permission(StrEnum):
    GYM_READ = "gym:read"
    GYM_UPDATE = "gym:update"
    STAFF_READ = "staff:read"
    STAFF_INVITE = "staff:invite"
    STAFF_MANAGE = "staff:manage"
    AUDIT_READ = "audit:read"


ROLE_PERMISSIONS: Mapping[GymRole, frozenset[Permission]] = {
    GymRole.OWNER: frozenset(Permission),
    GymRole.MANAGER: frozenset(
        {
            Permission.GYM_READ,
            Permission.GYM_UPDATE,
            Permission.STAFF_READ,
            Permission.STAFF_INVITE,
            Permission.STAFF_MANAGE,
            Permission.AUDIT_READ,
        }
    ),
    GymRole.RECEPTIONIST: frozenset({Permission.GYM_READ, Permission.STAFF_READ}),
    GymRole.TRAINER: frozenset({Permission.GYM_READ}),
    GymRole.MEMBER: frozenset({Permission.GYM_READ}),
}

# Which roles an actor may invite, assign, change or remove. Owners are never managed
# through staff endpoints (ownership transfer is a separate, future flow), so a gym can
# never lose its owner by accident.
_MANAGEABLE_ROLES: Mapping[GymRole, frozenset[GymRole]] = {
    GymRole.OWNER: frozenset({GymRole.MANAGER, GymRole.RECEPTIONIST, GymRole.TRAINER}),
    GymRole.MANAGER: frozenset({GymRole.RECEPTIONIST, GymRole.TRAINER}),
    GymRole.RECEPTIONIST: frozenset(),
    GymRole.TRAINER: frozenset(),
    GymRole.MEMBER: frozenset(),
}

# Roles that can be granted through a staff invitation.
INVITABLE_ROLES: frozenset[GymRole] = frozenset(
    {GymRole.MANAGER, GymRole.RECEPTIONIST, GymRole.TRAINER}
)


def permissions_for(role: GymRole | str) -> frozenset[Permission]:
    return ROLE_PERMISSIONS.get(GymRole(role), frozenset())


def manageable_roles(role: GymRole | str) -> frozenset[GymRole]:
    return _MANAGEABLE_ROLES.get(GymRole(role), frozenset())


def can_manage(actor_role: GymRole | str, target_role: GymRole | str) -> bool:
    """True if `actor_role` may invite/assign/modify/remove someone with `target_role`."""
    return GymRole(target_role) in manageable_roles(actor_role)
