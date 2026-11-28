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
    # Gym customers using the member app (linked to a `members` row; Milestone 4).
    MEMBER = "member"


class Permission(StrEnum):
    GYM_READ = "gym:read"
    GYM_UPDATE = "gym:update"
    STAFF_READ = "staff:read"
    STAFF_INVITE = "staff:invite"
    STAFF_MANAGE = "staff:manage"
    AUDIT_READ = "audit:read"
    # Members (gym customers)
    MEMBERS_READ = "members:read"
    MEMBERS_READ_CONTACT = "members:read_contact"  # email, phone, address
    MEMBERS_CREATE = "members:create"
    MEMBERS_UPDATE = "members:update"
    MEMBERS_MANAGE_STATUS = "members:manage_status"  # activate / deactivate / suspend
    MEMBERS_NOTES = "members:notes"  # private staff notes
    # Membership plans
    PLANS_READ = "plans:read"
    PLANS_MANAGE = "plans:manage"
    # Member subscriptions
    SUBSCRIPTIONS_READ = "subscriptions:read"
    SUBSCRIPTIONS_CREATE = "subscriptions:create"  # assign and renew
    SUBSCRIPTIONS_CANCEL = "subscriptions:cancel"
    # Payments, invoices and finance (Milestone 3)
    PAYMENTS_READ = "payments:read"
    PAYMENTS_RECORD = "payments:record"  # cash/other/bank transfer entries, online checkout
    PAYMENTS_VERIFY = "payments:verify"  # approve or reject bank transfers
    PAYMENTS_REFUND = "payments:refund"
    INVOICES_READ = "invoices:read"
    INVOICES_MANAGE = "invoices:manage"  # cancel/adjust invoices, generate missing ones
    FINANCE_READ = "finance:read"  # revenue dashboard, reports, CSV export
    FINANCE_SETTINGS = "finance:settings"  # tax/invoice settings, payment methods, reminders
    NOTIFICATIONS_READ = "notifications:read"
    # Attendance (Milestone 4)
    ATTENDANCE_READ = "attendance:read"  # current visitors and attendance history
    ATTENDANCE_CHECK_IN = "attendance:check_in"  # scan QR codes, manual check-in/out
    ATTENDANCE_MANAGE = "attendance:manage"  # correct or void attendance records
    ATTENDANCE_REPORTS = "attendance:reports"  # analytics and CSV export
    # Member app: the signed-in member's own QR code, eligibility and visits. Only
    # memberships linked to a member record (role "member") can use these endpoints.
    SELF_ATTENDANCE = "self:attendance"
    # Trainers and workouts (Milestone 5). Trainers act only on members linked to them.
    TRAINERS_READ = "trainers:read"  # trainer list, profiles, availability
    TRAINERS_MANAGE = "trainers:manage"  # create/edit trainers, status, member links
    EXERCISES_READ = "exercises:read"
    EXERCISES_MANAGE = "exercises:manage"  # the gym's own exercises
    WORKOUTS_READ = "workouts:read"  # plans, assignments, progress (trainers: own members)
    WORKOUTS_MANAGE = "workouts:manage"  # build plans, assign them (trainers: own members)
    SESSIONS_READ = "sessions:read"  # personal-training schedule (trainers: their own)
    SESSIONS_MANAGE = "sessions:manage"  # book, reschedule, cancel, record outcome
    SESSIONS_OVERRIDE = "sessions:override"  # book outside a trainer's availability
    SELF_WORKOUTS = "self:workouts"  # member app: own plans, workout tracking, sessions
    # AI foundation (Milestone 6). Using AI is personal (own consent, own conversations);
    # administering it (gym settings, usage and cost reports) is for owners and managers.
    AI_USE = "ai:use"
    AI_ADMIN = "ai:admin"
    # Knowledge base (Milestone 6, Stage 2): upload/approve/delete gym documents.
    KNOWLEDGE_MANAGE = "knowledge:manage"


ROLE_PERMISSIONS: Mapping[GymRole, frozenset[Permission]] = {
    GymRole.OWNER: frozenset(Permission),
    # Managers run day-to-day operations: everything except what is reserved for owners
    # (currently nothing; ownership transfer and billing arrive in later milestones).
    GymRole.MANAGER: frozenset(Permission),
    # Front desk: registers members, keeps their details current and sells plans, but cannot
    # change a member's status, read private notes, cancel subscriptions or edit plans.
    GymRole.RECEPTIONIST: frozenset(
        {
            Permission.GYM_READ,
            Permission.STAFF_READ,
            Permission.MEMBERS_READ,
            Permission.MEMBERS_READ_CONTACT,
            Permission.MEMBERS_CREATE,
            Permission.MEMBERS_UPDATE,
            Permission.PLANS_READ,
            Permission.SUBSCRIPTIONS_READ,
            Permission.SUBSCRIPTIONS_CREATE,
            # Takes payments at the desk; approving transfers, refunds and reports are
            # reserved for owners and managers.
            Permission.PAYMENTS_READ,
            Permission.PAYMENTS_RECORD,
            Permission.INVOICES_READ,
            Permission.NOTIFICATIONS_READ,
            # Runs the front-desk scanner; corrections, voids and reports are for managers.
            Permission.ATTENDANCE_READ,
            Permission.ATTENDANCE_CHECK_IN,
            # Books personal-training sessions at the desk (within trainer availability).
            Permission.TRAINERS_READ,
            Permission.SESSIONS_READ,
            Permission.SESSIONS_MANAGE,
            Permission.AI_USE,
        }
    ),
    # Trainers see only what training needs: name, code, status, age/gender, emergency
    # contact and whether the membership is current - no contact details, notes or money.
    # Trainers may also see who is in the gym and past visits (names and codes only).
    GymRole.TRAINER: frozenset(
        {
            Permission.GYM_READ,
            Permission.MEMBERS_READ,
            Permission.PLANS_READ,
            Permission.ATTENDANCE_READ,
            # Coaching, limited to members linked to the trainer (checked in the services).
            Permission.EXERCISES_READ,
            Permission.EXERCISES_MANAGE,
            Permission.WORKOUTS_READ,
            Permission.WORKOUTS_MANAGE,
            Permission.SESSIONS_READ,
            Permission.SESSIONS_MANAGE,
            Permission.AI_USE,
        }
    ),
    GymRole.MEMBER: frozenset(
        {
            Permission.GYM_READ,
            Permission.SELF_ATTENDANCE,
            Permission.SELF_WORKOUTS,
            Permission.AI_USE,
        }
    ),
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
