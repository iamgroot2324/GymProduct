"""Password hashing, opaque token generation and JWT access tokens.

* Passwords are hashed with Argon2id (argon2-cffi, RFC 9106 parameters). Hashing is
  CPU/memory heavy, so async callers must run these helpers in a worker thread.
* Refresh tokens and invitation tokens are 256-bit random strings. Only their SHA-256
  digest is stored, so a database leak does not expose usable tokens.
* Access tokens are short-lived JWTs carrying only the user id and session id. Roles and
  gym access are always resolved from the database, never from token claims.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings

_password_hasher = PasswordHasher()  # Argon2id, library-maintained secure defaults

ACCESS_TOKEN_TYPE = "access"  # noqa: S105 - token type label, not a secret


# --- Passwords ------------------------------------------------------------------------


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """True when the stored hash uses weaker parameters than the current defaults."""
    try:
        return _password_hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return _password_hasher.hash(secrets.token_urlsafe(16))


def simulate_password_verification(password: str) -> None:
    """Spend the same time as a real verification (used when the account does not exist),
    so response timing does not reveal which emails are registered."""
    verify_password(_dummy_hash(), password)


# --- Opaque tokens --------------------------------------------------------------------


def generate_opaque_token() -> str:
    """URL-safe random token with 256 bits of entropy."""
    return secrets.token_urlsafe(32)


def hash_opaque_token(token: str) -> str:
    """Deterministic digest used to look tokens up without storing them."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# --- JWT access tokens ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    user_id: uuid.UUID
    session_id: uuid.UUID
    token_id: str
    issued_at: datetime
    expires_at: datetime


class AccessTokenInvalid(Exception):
    """The token is malformed, tampered with, or not an access token."""


class AccessTokenExpired(AccessTokenInvalid):
    """The token was valid but its `exp` has passed."""


def create_access_token(
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[str, datetime]:
    issued_at = now or datetime.now(UTC)
    expires_at = issued_at + timedelta(minutes=settings.access_token_ttl_minutes)
    payload: dict[str, Any] = {
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "sub": str(user_id),
        "sid": str(session_id),
        "jti": uuid.uuid4().hex,
        "typ": ACCESS_TOKEN_TYPE,
        "iat": int(issued_at.timestamp()),
        "nbf": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(
        payload,
        settings.jwt_secret_key.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    return token, datetime.fromtimestamp(payload["exp"], tz=UTC)


def decode_access_token(token: str, settings: Settings) -> AccessTokenClaims:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],  # never accept "none" or other algorithms
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            leeway=settings.jwt_leeway_seconds,
            options={"require": ["exp", "iat", "nbf", "sub", "sid", "jti", "iss", "aud", "typ"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AccessTokenExpired("Access token has expired.") from exc
    except jwt.PyJWTError as exc:
        raise AccessTokenInvalid("Access token is invalid.") from exc

    if payload.get("typ") != ACCESS_TOKEN_TYPE:
        raise AccessTokenInvalid("Token is not an access token.")
    try:
        return AccessTokenClaims(
            user_id=uuid.UUID(str(payload["sub"])),
            session_id=uuid.UUID(str(payload["sid"])),
            token_id=str(payload["jti"]),
            issued_at=datetime.fromtimestamp(int(payload["iat"]), tz=UTC),
            expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=UTC),
        )
    except (ValueError, TypeError) as exc:
        raise AccessTokenInvalid("Access token claims are malformed.") from exc
