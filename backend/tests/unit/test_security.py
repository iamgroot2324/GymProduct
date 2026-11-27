from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.security import (
    AccessTokenExpired,
    AccessTokenInvalid,
    create_access_token,
    decode_access_token,
    generate_opaque_token,
    hash_opaque_token,
    hash_password,
    password_needs_rehash,
    verify_password,
)
from tests.settings import make_settings

SETTINGS = make_settings()


def test_password_hashing_uses_argon2id_with_random_salt() -> None:
    first, second = hash_password("Correct-Horse-9"), hash_password("Correct-Horse-9")
    assert first.startswith("$argon2id$")
    assert first != second  # unique salt per hash
    assert verify_password(first, "Correct-Horse-9")
    assert not verify_password(first, "correct-horse-9")
    assert not password_needs_rehash(first)


def test_verify_password_tolerates_corrupt_hashes() -> None:
    assert not verify_password("not-a-hash", "whatever")
    assert password_needs_rehash("not-a-hash")


def test_opaque_tokens_are_random_and_hashed_deterministically() -> None:
    tokens = {generate_opaque_token() for _ in range(100)}
    assert len(tokens) == 100
    token = tokens.pop()
    assert len(token) >= 43  # 32 random bytes, base64url
    assert hash_opaque_token(token) == hash_opaque_token(token)
    assert len(hash_opaque_token(token)) == 64


def test_access_token_round_trip() -> None:
    user_id, session_id = uuid.uuid4(), uuid.uuid4()
    token, expires_at = create_access_token(
        user_id=user_id, session_id=session_id, settings=SETTINGS
    )
    claims = decode_access_token(token, SETTINGS)
    assert (claims.user_id, claims.session_id) == (user_id, session_id)
    assert claims.expires_at == expires_at
    assert timedelta(minutes=14) < expires_at - datetime.now(UTC) <= timedelta(minutes=15)


def test_access_token_contains_no_authorization_data() -> None:
    token, _ = create_access_token(user_id=uuid.uuid4(), session_id=uuid.uuid4(), settings=SETTINGS)
    payload = jwt.decode(token, options={"verify_signature": False})
    assert set(payload) == {"iss", "aud", "sub", "sid", "jti", "typ", "iat", "nbf", "exp"}


def test_expired_access_token() -> None:
    token, _ = create_access_token(
        user_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        settings=SETTINGS,
        now=datetime.now(UTC) - timedelta(minutes=30),
    )
    with pytest.raises(AccessTokenExpired):
        decode_access_token(token, SETTINGS)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: jwt.encode(p, "another-secret-another-secret-another-secret!", algorithm="HS256"),
        lambda p: jwt.encode(p, key=None, algorithm="none"),
        lambda p: jwt.encode(
            {**p, "iss": "evil"}, SETTINGS.jwt_secret_key.get_secret_value(), algorithm="HS256"
        ),
        lambda p: jwt.encode(
            {**p, "typ": "refresh"}, SETTINGS.jwt_secret_key.get_secret_value(), algorithm="HS256"
        ),
        lambda p: jwt.encode(
            {k: v for k, v in p.items() if k != "sid"},
            SETTINGS.jwt_secret_key.get_secret_value(),
            algorithm="HS256",
        ),
        lambda p: jwt.encode(
            {**p, "sub": "not-a-uuid"},
            SETTINGS.jwt_secret_key.get_secret_value(),
            algorithm="HS256",
        ),
    ],
    ids=["wrong-key", "alg-none", "wrong-issuer", "wrong-type", "missing-sid", "bad-sub"],
)
def test_invalid_access_tokens_are_rejected(mutate) -> None:  # type: ignore[no-untyped-def]
    token, _ = create_access_token(user_id=uuid.uuid4(), session_id=uuid.uuid4(), settings=SETTINGS)
    payload = jwt.decode(token, options={"verify_signature": False})
    with pytest.raises(AccessTokenInvalid):
        decode_access_token(mutate(payload), SETTINGS)
