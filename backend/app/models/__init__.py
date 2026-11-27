"""ORM models. Importing this package registers every table on `Base.metadata`
(required by Alembic autogenerate/check)."""

from app.models.attendance import (
    AttendanceEvent,
    AttendanceEventAction,
    AttendanceMethod,
    AttendanceQrCredential,
    AttendanceRecord,
    AttendanceScanAttempt,
    AttendanceStatus,
    CheckOutMethod,
    ScanOutcome,
)
from app.models.audit_log import AuditAction, AuditLog
from app.models.auth_session import AuthSession, ClientType, RefreshToken
from app.models.finance import (
    COLLECTED_STATUSES,
    ONLINE_METHODS,
    BillingSettings,
    GatewayEvent,
    Invoice,
    InvoiceItem,
    InvoiceStatus,
    Payment,
    PaymentMethod,
    PaymentProof,
    PaymentRefund,
)
from app.models.finance import PaymentStatus as PaymentRecordStatus
from app.models.gym import Gym, GymStatus
from app.models.invitation import InvitationStatus, StaffInvitation
from app.models.member import Gender, Member, MemberPhoto, MemberStatus
from app.models.membership import GymMembership, MembershipStatus
from app.models.notification import (
    MemberNotificationPreference,
    Notification,
    NotificationChannel,
    NotificationKind,
    NotificationStatus,
)
from app.models.organization import Organization
from app.models.plan import MembershipPlan
from app.models.subscription import MemberSubscription, PaymentStatus, SubscriptionStatus
from app.models.user import User

__all__ = [
    "COLLECTED_STATUSES",
    "ONLINE_METHODS",
    "AttendanceEvent",
    "AttendanceEventAction",
    "AttendanceMethod",
    "AttendanceQrCredential",
    "AttendanceRecord",
    "AttendanceScanAttempt",
    "AttendanceStatus",
    "AuditAction",
    "AuditLog",
    "AuthSession",
    "BillingSettings",
    "CheckOutMethod",
    "ClientType",
    "GatewayEvent",
    "Gender",
    "Gym",
    "GymMembership",
    "GymStatus",
    "InvitationStatus",
    "Invoice",
    "InvoiceItem",
    "InvoiceStatus",
    "Member",
    "MemberNotificationPreference",
    "MemberPhoto",
    "MemberStatus",
    "MemberSubscription",
    "MembershipPlan",
    "MembershipStatus",
    "Notification",
    "NotificationChannel",
    "NotificationKind",
    "NotificationStatus",
    "Organization",
    "Payment",
    "PaymentMethod",
    "PaymentProof",
    "PaymentRecordStatus",
    "PaymentRefund",
    "PaymentStatus",
    "RefreshToken",
    "ScanOutcome",
    "StaffInvitation",
    "SubscriptionStatus",
    "User",
]
