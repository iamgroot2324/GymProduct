"""Access-token validation and refresh-token rotation, expiry, revocation and reuse."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
from httpx import ASGITransport, AsyncClient

from app.core.security import create_access_token
from tests.integration.conftest import ApiFactory
from tests.integration.helpers import (
    API,
    PASSWORD,
    bearer,
    db_execute,
    db_scalar,
    error_code,
    register,
)
from tests.settings import JWT_SECRET, make_settings


def _claims(access_token: str) -> dict[str, str]:
    return jwt.decode(access_token, options={"verify_signature": False})


async def _me(client: AsyncClient, token: str) -> tuple[int, str]:
    response = await client.get(f"{API}/auth/me", headers=bearer(token))
    code = response.json()["error"]["code"] if response.status_code != 200 else ""
    return response.status_code, code


# --- Access tokens ---------------------------------------------------------------------


async def test_expired_access_token_is_rejected_with_specific_code(client: AsyncClient) -> None:
    body = await register(client, email="expired@example.com")
    claims = _claims(body["access_token"])
    expired, _ = create_access_token(
        user_id=uuid.UUID(claims["sub"]),
        session_id=uuid.UUID(claims["sid"]),
        settings=make_settings(),
        now=datetime.now(UTC) - timedelta(hours=1),
    )
    assert await _me(client, expired) == (401, "token_expired")


async def test_tampered_and_forged_tokens_are_rejected(client: AsyncClient) -> None:
    body = await register(client, email="forged@example.com")
    claims = _claims(body["access_token"])

    forged_with_other_key = jwt.encode(claims, "x" * 64, algorithm="HS256")
    unsigned = jwt.encode(claims, key=None, algorithm="none")
    wrong_audience = jwt.encode({**claims, "aud": "someone-else"}, JWT_SECRET, algorithm="HS256")
    not_an_access_token = jwt.encode({**claims, "typ": "refresh"}, JWT_SECRET, algorithm="HS256")
    header, payload, signature = body["access_token"].split(".")
    tampered = f"{header}.{payload}.{signature[:-4]}AAAA"

    for token in (
        forged_with_other_key,
        unsigned,
        wrong_audience,
        not_an_access_token,
        tampered,
        "garbage",
    ):
        assert await _me(client, token) == (401, "invalid_token"), token


async def test_token_for_unknown_session_is_rejected(client: AsyncClient) -> None:
    body = await register(client, email="ghost@example.com")
    token, _ = create_access_token(
        user_id=uuid.UUID(body["user"]["id"]),
        session_id=uuid.uuid4(),  # never issued
        settings=make_settings(),
    )
    assert await _me(client, token) == (401, "invalid_token")


async def test_token_of_expired_session_is_rejected(client: AsyncClient) -> None:
    body = await register(client, email="old-session@example.com")
    sid = _claims(body["access_token"])["sid"]
    await db_execute(
        "UPDATE auth_sessions SET created_at = now() - interval '40 days', "
        "expires_at = now() - interval '1 day' WHERE id = :sid",
        sid=sid,
    )
    assert await _me(client, body["access_token"]) == (401, "session_revoked")


# --- Refresh tokens (mobile: token in body) -------------------------------------------------


async def test_refresh_rotates_token_pair(client: AsyncClient) -> None:
    body = await register(client, email="rotate@example.com")
    response = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": body["refresh_token"]}
    )
    assert response.status_code == 200, response.text
    rotated = response.json()
    assert rotated["refresh_token"] and rotated["refresh_token"] != body["refresh_token"]
    assert rotated["access_token"] != body["access_token"]
    assert "set-cookie" not in response.headers  # mobile transport never uses cookies
    assert await _me(client, rotated["access_token"]) == (200, "")
    # Rotation keeps the same session.
    assert _claims(rotated["access_token"])["sid"] == _claims(body["access_token"])["sid"]


async def test_refresh_token_reuse_revokes_the_whole_session(client: AsyncClient) -> None:
    body = await register(client, email="reuse@example.com")
    first = await client.post(f"{API}/auth/refresh", json={"refresh_token": body["refresh_token"]})
    new_pair = first.json()

    # An attacker replays the old (already rotated) token...
    replay = await client.post(f"{API}/auth/refresh", json={"refresh_token": body["refresh_token"]})
    assert replay.status_code == 401
    assert error_code(replay) == "refresh_token_reused"

    # ...which kills the session for everyone: the legitimate new tokens stop working too.
    after = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": new_pair["refresh_token"]}
    )
    assert after.status_code == 401
    assert error_code(after) == "session_revoked"
    assert await _me(client, new_pair["access_token"]) == (401, "session_revoked")

    reason = await db_scalar(
        "SELECT revoked_reason FROM auth_sessions WHERE id = :sid",
        sid=_claims(body["access_token"])["sid"],
    )
    assert reason == "refresh_token_reuse"
    audited = await db_scalar(
        "SELECT count(*) FROM audit_logs WHERE action = 'auth.refresh_token_reuse_detected'"
    )
    assert audited == 1


async def test_expired_refresh_token_is_rejected(client: AsyncClient) -> None:
    body = await register(client, email="stale@example.com")
    await db_execute(
        "UPDATE refresh_tokens SET created_at = now() - interval '20 days', "
        "expires_at = now() - interval '1 minute'"
    )
    response = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": body["refresh_token"]}
    )
    assert response.status_code == 401
    assert error_code(response) == "refresh_token_expired"


async def test_unknown_and_missing_refresh_tokens(client: AsyncClient) -> None:
    unknown = await client.post(f"{API}/auth/refresh", json={"refresh_token": "x" * 43})
    assert unknown.status_code == 401
    assert error_code(unknown) == "invalid_refresh_token"

    missing = await client.post(f"{API}/auth/refresh")
    assert missing.status_code == 401
    assert error_code(missing) == "refresh_token_missing"


async def test_refresh_rejected_for_disabled_account(client: AsyncClient) -> None:
    body = await register(client, email="banned@example.com")
    await db_execute("UPDATE users SET is_active = false WHERE email = 'banned@example.com'")
    response = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": body["refresh_token"]}
    )
    assert response.status_code == 401
    assert error_code(response) == "account_disabled"


# --- Refresh tokens (web: HttpOnly cookie) ---------------------------------------------------


async def test_web_refresh_uses_and_rotates_cookie(make_api: ApiFactory) -> None:
    app, client = await make_api()
    registered = await client.post(
        f"{API}/auth/register",
        json={"full_name": "Web User", "email": "web@example.com", "password": PASSWORD},
    )
    original_cookie = registered.cookies["gymnexus_refresh"]

    # The browser sends the cookie automatically; nothing in the body.
    refreshed = await client.post(f"{API}/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["refresh_token"] is None
    rotated_cookie = refreshed.cookies["gymnexus_refresh"]
    assert rotated_cookie and rotated_cookie != original_cookie

    # Replaying the original cookie value (fresh client, no cookie jar) is reuse: rejected,
    # the session is revoked and the response tells the browser to drop the cookie.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        replay = await other.post(
            f"{API}/auth/refresh", headers={"Cookie": f"gymnexus_refresh={original_cookie}"}
        )
    assert replay.status_code == 401
    assert error_code(replay) == "refresh_token_reused"
    assert 'gymnexus_refresh=""' in replay.headers["set-cookie"]

    after = await client.post(f"{API}/auth/refresh")
    assert after.status_code == 401
    assert error_code(after) == "session_revoked"
