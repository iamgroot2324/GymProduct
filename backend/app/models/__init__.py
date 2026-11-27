"""ORM models. Importing this package registers every table on `Base.metadata`
(required by Alembic autogenerate/check)."""

from app.models.audit_log import AuditAction, AuditLog
from app.models.auth_session import AuthSession, ClientType, RefreshToken
from app.models.gym import Gym, GymStatus
from app.models.invitation import InvitationStatus, StaffInvitation
from app.models.member import Gender, Member, MemberPhoto, MemberStatus
from app.models.membership import GymMembership, MembershipStatus
from app.models.organization import Organization
from app.models.plan import MembershipPlan
from app.models.subscription import MemberSubscription, PaymentStatus, SubscriptionStatus
from app.models.user import User

__all__ = [
    "AuditAction",
    "AuditLog",
    "AuthSession",
    "ClientType",
    "Gender",
    "Gym",
    "GymMembership",
    "GymStatus",
    "InvitationStatus",
    "Member",
    "MemberPhoto",
    "MemberStatus",
    "MemberSubscription",
    "MembershipPlan",
    "MembershipStatus",
    "Organization",
    "PaymentStatus",
    "RefreshToken",
    "StaffInvitation",
    "SubscriptionStatus",
    "User",
]
