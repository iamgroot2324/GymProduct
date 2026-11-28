"""FastAPI dependencies: database session, settings, authentication and tenant guards.

Typical gym-scoped endpoint::

    @router.get("/gyms/{gym_id}/staff")
    async def list_staff(ctx: StaffReader, db: DbSession): ...

`StaffReader` authenticates the bearer token, loads the caller's membership for `gym_id`
(404 if none), checks the `staff:read` permission (403 if missing) and scopes the
database session's RLS context to that gym.
"""

from __future__ import annotations

import ipaddress
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, cast

from fastapi import Depends, Header, Path, Query, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.context import RequestMeta
from app.core.errors import AuthenticationError, PermissionDeniedError
from app.core.rate_limit import RateLimiter
from app.core.rbac import Permission
from app.db.session import set_rls_context
from app.models import AuthSession, ClientType, User
from app.services import auth as auth_service
from app.services.email import EmailSender
from app.services.gateways.base import PaymentGateway
from app.services.tenancy import GymContext, resolve_gym_context

# --- Infrastructure -----------------------------------------------------------------


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """One session (and unit of work) per request; uncommitted work is rolled back."""
    session_factory = cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)
    async with session_factory() as session:
        yield session


def get_settings_dep(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_rate_limiter(request: Request) -> RateLimiter:
    return cast(RateLimiter, request.app.state.rate_limiter)


def get_email_sender(request: Request) -> EmailSender | None:
    return cast(EmailSender | None, request.app.state.email_sender)


def get_request_meta(request: Request) -> RequestMeta:
    ip: str | None = None
    if request.client and request.client.host:
        try:
            ip = str(ipaddress.ip_address(request.client.host))
        except ValueError:
            ip = None
    user_agent = request.headers.get("user-agent")
    return RequestMeta(
        ip_address=ip,
        user_agent=user_agent[:512] if user_agent else None,
        request_id=getattr(request.state, "request_id", None),
    )


def get_client_type(
    x_client_type: Annotated[
        ClientType,
        Header(
            alias="X-Client-Type",
            description="`web` (default): refresh token in an HttpOnly cookie. "
            "`mobile`: refresh token returned in the response body.",
        ),
    ] = ClientType.WEB,
) -> ClientType:
    return x_client_type


DbSession = Annotated[AsyncSession, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
RateLimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]
EmailSenderDep = Annotated[EmailSender | None, Depends(get_email_sender)]
RequestMetaDep = Annotated[RequestMeta, Depends(get_request_meta)]
ClientTypeDep = Annotated[ClientType, Depends(get_client_type)]


@dataclass(frozen=True, slots=True)
class Pagination:
    limit: int
    offset: int


def get_pagination(
    limit: Annotated[int, Query(ge=1, le=100, description="Page size (max 100).")] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> Pagination:
    return Pagination(limit=limit, offset=offset)


PaginationDep = Annotated[Pagination, Depends(get_pagination)]

# --- Authentication -------------------------------------------------------------------

_bearer_scheme = HTTPBearer(
    auto_error=False,
    description="Access token from /auth/login, /auth/register or /auth/refresh.",
)


@dataclass(frozen=True, slots=True)
class AuthContext:
    user: User
    session: AuthSession


async def get_auth_context(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer_scheme)],
    db: DbSession,
    settings: SettingsDep,
) -> AuthContext:
    if credentials is None or not credentials.credentials:
        raise AuthenticationError()
    user, auth_session = await auth_service.authenticate_access_token(
        db, token=credentials.credentials, settings=settings
    )
    await set_rls_context(db, user_id=user.id)
    return AuthContext(user=user, session=auth_session)


CurrentAuth = Annotated[AuthContext, Depends(get_auth_context)]

# --- Tenant (gym) authorization --------------------------------------------------------


async def get_gym_context(
    gym_id: Annotated[uuid.UUID, Path(description="Gym to act on.")],
    auth: CurrentAuth,
    db: DbSession,
) -> GymContext:
    return await resolve_gym_context(db, user=auth.user, gym_id=gym_id)


def require_permission(permission: Permission) -> Callable[..., Awaitable[GymContext]]:
    """Dependency factory: resolve the gym context and require `permission` in it."""

    async def _require(ctx: Annotated[GymContext, Depends(get_gym_context)]) -> GymContext:
        if permission not in ctx.permissions:
            raise PermissionDeniedError(
                f"Your role ({ctx.role.value}) does not allow this action.",
                code="insufficient_permissions",
            )
        return ctx

    _require.__name__ = f"require_{permission.value.replace(':', '_')}"
    return _require


GymReader = Annotated[GymContext, Depends(require_permission(Permission.GYM_READ))]
AttendanceReader = Annotated[GymContext, Depends(require_permission(Permission.ATTENDANCE_READ))]
AttendanceDesk = Annotated[GymContext, Depends(require_permission(Permission.ATTENDANCE_CHECK_IN))]
AttendanceManager = Annotated[GymContext, Depends(require_permission(Permission.ATTENDANCE_MANAGE))]
AttendanceReports = Annotated[
    GymContext, Depends(require_permission(Permission.ATTENDANCE_REPORTS))
]
SelfAttendance = Annotated[GymContext, Depends(require_permission(Permission.SELF_ATTENDANCE))]
GymEditor = Annotated[GymContext, Depends(require_permission(Permission.GYM_UPDATE))]
StaffReader = Annotated[GymContext, Depends(require_permission(Permission.STAFF_READ))]
StaffInviter = Annotated[GymContext, Depends(require_permission(Permission.STAFF_INVITE))]
StaffManager = Annotated[GymContext, Depends(require_permission(Permission.STAFF_MANAGE))]
AuditReader = Annotated[GymContext, Depends(require_permission(Permission.AUDIT_READ))]
MembersReader = Annotated[GymContext, Depends(require_permission(Permission.MEMBERS_READ))]
MembersCreator = Annotated[GymContext, Depends(require_permission(Permission.MEMBERS_CREATE))]
MembersEditor = Annotated[GymContext, Depends(require_permission(Permission.MEMBERS_UPDATE))]
MemberStatusManager = Annotated[
    GymContext, Depends(require_permission(Permission.MEMBERS_MANAGE_STATUS))
]
PlansReader = Annotated[GymContext, Depends(require_permission(Permission.PLANS_READ))]
PlansManager = Annotated[GymContext, Depends(require_permission(Permission.PLANS_MANAGE))]
SubscriptionsReader = Annotated[
    GymContext, Depends(require_permission(Permission.SUBSCRIPTIONS_READ))
]
SubscriptionsCreator = Annotated[
    GymContext, Depends(require_permission(Permission.SUBSCRIPTIONS_CREATE))
]
SubscriptionsCanceller = Annotated[
    GymContext, Depends(require_permission(Permission.SUBSCRIPTIONS_CANCEL))
]
PaymentsReader = Annotated[GymContext, Depends(require_permission(Permission.PAYMENTS_READ))]
PaymentsRecorder = Annotated[GymContext, Depends(require_permission(Permission.PAYMENTS_RECORD))]
PaymentsVerifier = Annotated[GymContext, Depends(require_permission(Permission.PAYMENTS_VERIFY))]
PaymentsRefunder = Annotated[GymContext, Depends(require_permission(Permission.PAYMENTS_REFUND))]
InvoicesReader = Annotated[GymContext, Depends(require_permission(Permission.INVOICES_READ))]
InvoicesManager = Annotated[GymContext, Depends(require_permission(Permission.INVOICES_MANAGE))]
FinanceReader = Annotated[GymContext, Depends(require_permission(Permission.FINANCE_READ))]
FinanceAdmin = Annotated[GymContext, Depends(require_permission(Permission.FINANCE_SETTINGS))]
TrainersReader = Annotated[GymContext, Depends(require_permission(Permission.TRAINERS_READ))]
TrainersManager = Annotated[GymContext, Depends(require_permission(Permission.TRAINERS_MANAGE))]
ExercisesReader = Annotated[GymContext, Depends(require_permission(Permission.EXERCISES_READ))]
ExercisesManager = Annotated[GymContext, Depends(require_permission(Permission.EXERCISES_MANAGE))]
WorkoutsReader = Annotated[GymContext, Depends(require_permission(Permission.WORKOUTS_READ))]
WorkoutsManager = Annotated[GymContext, Depends(require_permission(Permission.WORKOUTS_MANAGE))]
SelfWorkouts = Annotated[GymContext, Depends(require_permission(Permission.SELF_WORKOUTS))]
SessionsReader = Annotated[GymContext, Depends(require_permission(Permission.SESSIONS_READ))]
SessionsManager = Annotated[GymContext, Depends(require_permission(Permission.SESSIONS_MANAGE))]
NotificationsReader = Annotated[
    GymContext, Depends(require_permission(Permission.NOTIFICATIONS_READ))
]


def get_gateways(request: Request) -> dict[str, PaymentGateway]:
    return cast(dict[str, PaymentGateway], request.app.state.gateways)


GatewaysDep = Annotated[dict[str, PaymentGateway], Depends(get_gateways)]
