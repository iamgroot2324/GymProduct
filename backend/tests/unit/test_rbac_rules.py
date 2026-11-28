from __future__ import annotations

from app.core.rbac import INVITABLE_ROLES, GymRole, Permission, can_manage, permissions_for


def test_owner_has_every_permission() -> None:
    assert permissions_for(GymRole.OWNER) == frozenset(Permission)


def test_permissions_narrow_down_the_hierarchy() -> None:
    owner, manager, receptionist, trainer = (
        permissions_for(role)
        for role in (GymRole.OWNER, GymRole.MANAGER, GymRole.RECEPTIONIST, GymRole.TRAINER)
    )
    assert receptionist < manager <= owner
    assert trainer < manager
    assert Permission.STAFF_INVITE not in receptionist
    # Milestone 5: trainers and receptionists have different, non-nested duties - trainers
    # coach (exercises, workout plans), the front desk handles money and desk bookings.
    assert {Permission.WORKOUTS_MANAGE, Permission.EXERCISES_MANAGE} <= trainer - receptionist
    assert {Permission.PAYMENTS_RECORD, Permission.TRAINERS_READ} <= receptionist - trainer
    assert Permission.SESSIONS_OVERRIDE not in receptionist | trainer
    # Milestone 6: everyone may use AI (with their own consent); administering it is managerial.
    assert all(Permission.AI_USE in permissions_for(r) for r in GymRole)
    assert Permission.AI_ADMIN not in receptionist | trainer | permissions_for("member")
    # Member-app logins see the gym and use their own attendance and workouts/sessions only.
    assert permissions_for("member") == {
        Permission.AI_USE,
        Permission.GYM_READ,
        Permission.SELF_ATTENDANCE,
        Permission.SELF_WORKOUTS,
    }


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


def test_attendance_permissions() -> None:
    receptionist, trainer = permissions_for("receptionist"), permissions_for("trainer")
    assert {Permission.ATTENDANCE_READ, Permission.ATTENDANCE_CHECK_IN} <= receptionist
    assert Permission.ATTENDANCE_MANAGE not in receptionist
    assert Permission.ATTENDANCE_REPORTS not in receptionist
    assert trainer & {p for p in Permission if p.value.startswith("attendance:")} == {
        Permission.ATTENDANCE_READ
    }
    assert Permission.SELF_ATTENDANCE not in receptionist | trainer
