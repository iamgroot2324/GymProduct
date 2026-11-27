"""Authentication: registration, login, refresh-token rotation, logout and access-token checks.

Session model
-------------
* Signing in creates an `AuthSession` (one per device/browser) with an absolute expiry.
* The client receives a short-lived JWT access token and an opaque refresh token.
* `refresh_tokens()` exchanges a refresh token for a new pair and marks the old token as
  rotated. Presenting a rotated token again indicates it was stolen/replayed, so the whole
  session is revoked (OAuth 2.0 Security BCP "refresh token rotation" + reuse detection).
* Every authenticated request re-checks the session row, so logout takes effect
  immediately for access tokens too, not only when they expire.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

from anyio import to_thread
from sqlalchemy import CursorResult, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.context import RequestMeta
from app.core.errors import (
    AuthenticationError,
    ConflictError,
    InvalidCredentialsError,
    InvalidTokenError,
    PermissionDeniedError,
    SessionRevokedError,
    TokenExpiredError,
)
from app.core.security import (
    AccessTokenExpired,
    AccessTokenInvalid,
    create_access_token,
    decode_access_token,
    generate_opaque_token,
    hash_opaque_token,
    hash_password,
    password_needs_rehash,
    simulate_password_verification,
    verify_password,
)
from app.db.base import utcnow
from app.db.errors import violates_constraint
from app.models import AuditAction, AuthSession, ClientType, RefreshToken, User
from app.services.audit import record_audit_event

logger = logging.getLogger(__name__)

REVOKED_LOGOUT = "logout"
REVOKED_LOGOUT_ALL = "logout_all"
REVOKED_REUSE = "refresh_token_reuse"
REVOKED_ACCOUNT_DISABLED = "account_disabled"


class AccountDisabledError(PermissionDeniedError):
    code = "account_disabled"
    default_message = "This account has been disabled. Please contact support."


@dataclass(frozen=True, slots=True)
class IssuedTokens:
    access_token: str
    access_token_expires_at: datetime
    refresh_token: str
    refresh_token_expires_at: datetime
    session_id: uuid.UUID


def _new_refresh_token(
    auth_session: AuthSession, settings: Settings, now: datetime
) -> tuple[str, RefreshToken]:
    raw = generate_opaque_token()
    # A refresh token never outlives the session's absolute expiry.
    expires_at = min(now + timedelta(days=settings.refresh_token_ttl_days), auth_session.expires_at)
    row = RefreshToken(
        id=uuid.uuid4(),
        session_id=auth_session.id,
        token_hash=hash_opaque_token(raw),
        created_at=now,
        expires_at=expires_at,
    )
    return raw, row


def _start_session(
    db: AsyncSession,
    *,
    user: User,
    client_type: ClientType,
    meta: RequestMeta,
    settings: Settings,
    now: datetime,
) -> IssuedTokens:
    auth_session = AuthSession(
        id=uuid.uuid4(),
        user_id=user.id,
        client_type=client_type.value,
        user_agent=meta.user_agent,
        ip_address=meta.ip_address,
        created_at=now,
        last_used_at=now,
        expires_at=now + timedelta(days=settings.session_absolute_ttl_days),
    )
    raw_refresh, refresh_row = _new_refresh_token(auth_session, settings, now)
    db.add_all([auth_session, refresh_row])
    access_token, access_expires_at = create_access_token(
        user_id=user.id, session_id=auth_session.id, settings=settings, now=now
    )
    return IssuedTokens(
        access_token=access_token,
        access_token_expires_at=access_expires_at,
        refresh_token=raw_refresh,
        refresh_token_expires_at=refresh_row.expires_at,
        session_id=auth_session.id,
    )


async def register_user(
    db: AsyncSession,
    *,
    full_name: str,
    email: str,
    password: str,
    client_type: ClientType,
    meta: RequestMeta,
    settings: Settings,
) -> tuple[User, IssuedTokens]:
    """Create an account and sign it in. Emails are unique case-insensitively."""
    duplicate = ConflictError(
        "An account with this email address already exists.", code="email_already_registered"
    )
    if await db.scalar(select(User.id).where(User.email == email)) is not None:
        raise duplicate

    password_hash = await to_thread.run_sync(hash_password, password)
    now = utcnow()
    user = User(
        id=uuid.uuid4(),
        email=email,
        full_name=full_name,
        password_hash=password_hash,
        is_active=True,
        last_login_at=now,
    )
    db.add(user)
    tokens = _start_session(
        db, user=user, client_type=client_type, meta=meta, settings=settings, now=now
    )
    record_audit_event(
        db,
        action=AuditAction.USER_REGISTERED,
        meta=meta,
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        details={"client_type": client_type.value},
    )
    try:
        await db.commit()
    except IntegrityError as exc:  # concurrent registration with the same email
        await db.rollback()
        if violates_constraint(exc, "uq_users_email"):
            raise duplicate from exc
        raise
    return user, tokens


async def login(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    client_type: ClientType,
    meta: RequestMeta,
    settings: Settings,
) -> tuple[User, IssuedTokens]:
    user = await db.scalar(select(User).where(User.email == email))
    if user is None:
        # Same work and same error as a wrong password, so attackers cannot tell
        # registered emails apart by message or timing.
        await to_thread.run_sync(simulate_password_verification, password)
        logger.info("Login failed for an unknown account")
        raise InvalidCredentialsError()

    if not await to_thread.run_sync(verify_password, user.password_hash, password):
        record_audit_event(
            db,
            action=AuditAction.LOGIN_FAILED,
            meta=meta,
            actor_user_id=user.id,
            target_type="user",
            target_id=user.id,
            details={"reason": "invalid_password"},
        )
        await db.commit()
        raise InvalidCredentialsError()

    if not user.is_active:
        record_audit_event(
            db,
            action=AuditAction.LOGIN_FAILED,
            meta=meta,
            actor_user_id=user.id,
            target_type="user",
            target_id=user.id,
            details={"reason": "account_disabled"},
        )
        await db.commit()
        raise AccountDisabledError()

    if password_needs_rehash(user.password_hash):
        user.password_hash = await to_thread.run_sync(hash_password, password)

    now = utcnow()
    user.last_login_at = now
    tokens = _start_session(
        db, user=user, client_type=client_type, meta=meta, settings=settings, now=now
    )
    record_audit_event(
        db,
        action=AuditAction.LOGIN_SUCCEEDED,
        meta=meta,
        actor_user_id=user.id,
        target_type="auth_session",
        target_id=tokens.session_id,
        details={"client_type": client_type.value},
    )
    await db.commit()
    return user, tokens


async def refresh_tokens(
    db: AsyncSession, *, raw_refresh_token: str, meta: RequestMeta, settings: Settings
) -> tuple[User, IssuedTokens]:
    """Rotate a refresh token. Rows are locked so concurrent use of one token cannot
    produce two valid successors."""
    now = utcnow()
    token = await db.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == hash_opaque_token(raw_refresh_token))
        .with_for_update()
    )
    if token is None:
        raise InvalidTokenError("The refresh token is invalid.", code="invalid_refresh_token")

    auth_session = await db.scalar(
        select(AuthSession).where(AuthSession.id == token.session_id).with_for_update()
    )
    if auth_session is None:  # pragma: no cover - guaranteed by the foreign key
        raise InvalidTokenError("The refresh token is invalid.", code="invalid_refresh_token")

    if token.rotated_at is not None:
        # Reuse of an already-rotated token: assume theft and kill the session for both
        # the attacker and the legitimate client.
        if auth_session.revoked_at is None:
            auth_session.revoked_at = now
            auth_session.revoked_reason = REVOKED_REUSE
            record_audit_event(
                db,
                action=AuditAction.REFRESH_TOKEN_REUSE_DETECTED,
                meta=meta,
                actor_user_id=auth_session.user_id,
                target_type="auth_session",
                target_id=auth_session.id,
            )
            await db.commit()
            logger.warning("Refresh token reuse detected; session %s revoked", auth_session.id)
        raise InvalidTokenError(
            "This refresh token has already been used. Please sign in again.",
            code="refresh_token_reused",
        )

    if auth_session.revoked_at is not None:
        raise SessionRevokedError()
    if token.expires_at <= now or auth_session.expires_at <= now:
        raise TokenExpiredError(
            "Your session has expired. Please sign in again.", code="refresh_token_expired"
        )

    user = await db.get(User, auth_session.user_id)
    if user is None or not user.is_active:
        auth_session.revoked_at = now
        auth_session.revoked_reason = REVOKED_ACCOUNT_DISABLED
        await db.commit()
        raise AuthenticationError("This account has been disabled.", code="account_disabled")

    raw_new, new_token = _new_refresh_token(auth_session, settings, now)
    db.add(new_token)
    await db.flush()  # insert the successor first; replaced_by_id references it
    token.rotated_at = now
    token.replaced_by_id = new_token.id
    auth_session.last_used_at = now
    if meta.ip_address:
        auth_session.ip_address = meta.ip_address
    access_token, access_expires_at = create_access_token(
        user_id=user.id, session_id=auth_session.id, settings=settings, now=now
    )
    await db.commit()
    return user, IssuedTokens(
        access_token=access_token,
        access_token_expires_at=access_expires_at,
        refresh_token=raw_new,
        refresh_token_expires_at=new_token.expires_at,
        session_id=auth_session.id,
    )


async def authenticate_access_token(
    db: AsyncSession, *, token: str, settings: Settings
) -> tuple[User, AuthSession]:
    """Validate a bearer token and the session behind it."""
    try:
        claims = decode_access_token(token, settings)
    except AccessTokenExpired as exc:
        raise TokenExpiredError() from exc
    except AccessTokenInvalid as exc:
        raise InvalidTokenError() from exc

    row = (
        await db.execute(
            select(User, AuthSession)
            .join(AuthSession, AuthSession.user_id == User.id)
            .where(AuthSession.id == claims.session_id, User.id == claims.user_id)
        )
    ).first()
    if row is None:
        raise InvalidTokenError()
    user, auth_session = row
    if auth_session.revoked_at is not None or auth_session.expires_at <= utcnow():
        raise SessionRevokedError()
    if not user.is_active:
        raise AuthenticationError("This account has been disabled.", code="account_disabled")
    return user, auth_session


async def logout(
    db: AsyncSession, *, user: User, auth_session: AuthSession, meta: RequestMeta
) -> None:
    if auth_session.revoked_at is None:
        auth_session.revoked_at = utcnow()
        auth_session.revoked_reason = REVOKED_LOGOUT
    record_audit_event(
        db,
        action=AuditAction.LOGOUT,
        meta=meta,
        actor_user_id=user.id,
        target_type="auth_session",
        target_id=auth_session.id,
    )
    await db.commit()


async def logout_all(db: AsyncSession, *, user: User, meta: RequestMeta) -> int:
    """Revoke every active session of the user (all devices). Returns how many."""
    result = cast(
        CursorResult[Any],
        await db.execute(
            update(AuthSession)
            .where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=utcnow(), revoked_reason=REVOKED_LOGOUT_ALL)
        ),
    )
    revoked = result.rowcount
    record_audit_event(
        db,
        action=AuditAction.LOGOUT_ALL,
        meta=meta,
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
        details={"sessions_revoked": revoked},
    )
    await db.commit()
    return revoked
