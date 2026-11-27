from __future__ import annotations

from app.core.rbac import INVITABLE_ROLES, GymRole, Permission, can_manage, permissions_for


def test_owner_has_every_permission() -> None:
    assert permissions_for(GymRole.OWNER) == frozenset(Permission)


def test_permissions_narrow_down_the_hierarchy() -> None:
    owner, manager, receptionist, trainer = (
        permissions_for(role)
        for role in (GymRole.OWNER, GymRole.MANAGER, GymRole.RECEPTIONIST, GymRole.TRAINER)
    )
    assert trainer < receptionist < manager <= owner
    assert Permission.STAFF_INVITE not in receptionist
    assert permissions_for("member") == {Permission.GYM_READ}


def test_management_hierarchy() -> None:
    assert can_manage("owner", "manager")
    assert can_manage("manager", "trainer")
    assert can_manage("manager", "receptionist")
    assert not can_manage("manager", "manager")
    assert not can_manage("manager", "owner")
    assert not can_manage("owner", "owner")  # ownership is never managed via staff endpoints
    assert not can_manage("receptionist", "trainer")
    assert not can_manage("trainer", "trainer")


def test_owner_and_member_roles_are_not_invitable() -> None:
    assert GymRole.OWNER not in INVITABLE_ROLES
    assert GymRole.MEMBER not in INVITABLE_ROLES
