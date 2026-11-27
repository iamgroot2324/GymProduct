"""Registration, login, logout and current-user endpoints."""

from __future__ import annotations

from httpx import AsyncClient

from tests.integration.helpers import (
    API,
    PASSWORD,
    bearer,
    db_execute,
    db_scalar,
    error_code,
    login,
    register,
)

# --- Registration ---------------------------------------------------------------------


async def test_register_web_sets_httponly_refresh_cookie(client: AsyncClient) -> None:
    response = await client.post(
        f"{API}/auth/register",
        json={"full_name": "  Jane   Doe ", "email": "Jane.Doe@Example.com", "password": PASSWORD},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]
    assert 0 < body["expires_in"] <= 15 * 60
    assert body["refresh_token"] is None  # never exposed to browser JavaScript
    assert body["user"]["email"] == "jane.doe@example.com"
    assert body["user"]["full_name"] == "Jane Doe"
    assert "password" not in response.text and "hash" not in response.text

    cookie = response.headers["set-cookie"]
    assert cookie.startswith("gymnexus_refresh=")
    assert "HttpOnly" in cookie
    assert "Path=/api/v1/auth" in cookie
    assert "SameSite=lax" in cookie
    assert response.headers["cache-control"] == "no-store"


async def test_register_mobile_returns_refresh_token_in_body(client: AsyncClient) -> None:
    body = await register(client, email="mobile@example.com", client_type="mobile")
    assert body["refresh_token"] and len(body["refresh_token"]) >= 40


async def test_password_is_stored_as_argon2id_hash(client: AsyncClient) -> None:
    await register(client, email="hash@example.com")
    stored = await db_scalar("SELECT password_hash FROM users WHERE email = 'hash@example.com'")
    assert stored.startswith("$argon2id$")
    assert PASSWORD not in stored


async def test_register_duplicate_email_is_case_insensitive(client: AsyncClient) -> None:
    await register(client, email="dup@example.com")
    response = await client.post(
        f"{API}/auth/register",
        json={"full_name": "Someone Else", "email": "DUP@example.com", "password": PASSWORD},
    )
    assert response.status_code == 409
    assert error_code(response) == "email_already_registered"


async def test_register_validation_errors_are_clear(client: AsyncClient) -> None:
    response = await client.post(
        f"{API}/auth/register",
        json={"full_name": "", "email": "not-an-email", "password": "zqxjv"},
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    fields = {detail["field"] for detail in error["details"]}
    assert fields == {"full_name", "email", "password"}
    assert "zqxjv" not in response.text  # submitted values (e.g. passwords) are never echoed


async def test_register_requires_letter_and_digit(client: AsyncClient) -> None:
    response = await client.post(
        f"{API}/auth/register",
        json={"full_name": "Pat", "email": "pat@example.com", "password": "onlyletters"},
    )
    assert response.status_code == 422
    detail = response.json()["error"]["details"][0]
    assert detail["field"] == "password"
    assert detail["message"] == "Password must contain at least one letter and one number."


async def test_register_rejects_unknown_fields(client: AsyncClient) -> None:
    response = await client.post(
        f"{API}/auth/register",
        json={
            "full_name": "Pat",
            "email": "pat@example.com",
            "password": PASSWORD,
            "role": "owner",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["field"] == "role"


async def test_invalid_json_body_is_reported(client: AsyncClient) -> None:
    response = await client.post(
        f"{API}/auth/login",
        content=b'{"email": ',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert (
        response.json()["error"]["details"][0]["message"] == "The request body is not valid JSON."
    )


# --- Login ------------------------------------------------------------------------------


async def test_login_success_with_case_insensitive_email(client: AsyncClient) -> None:
    await register(client, email="login@example.com")
    response = await login(client, email="LOGIN@Example.com")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["email"] == "login@example.com"
    assert body["user"]["last_login_at"] is not None
    me = await client.get(f"{API}/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 200


async def test_login_wrong_password_and_unknown_email_look_identical(client: AsyncClient) -> None:
    await register(client, email="victim@example.com")
    wrong_password = await login(client, email="victim@example.com", password="Wrong-passw0rd")
    unknown_email = await login(client, email="nobody@example.com")
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json()["error"]["message"] == unknown_email.json()["error"]["message"]
    assert error_code(wrong_password) == error_code(unknown_email) == "invalid_credentials"
    assert wrong_password.headers["www-authenticate"].startswith("Bearer")


async def test_failed_login_is_audited(client: AsyncClient) -> None:
    body = await register(client, email="audit@example.com")
    await login(client, email="audit@example.com", password="Wrong-passw0rd")
    count = await db_scalar(
        "SELECT count(*) FROM audit_logs WHERE action = 'auth.login_failed' "
        "AND actor_user_id = :uid",
        uid=body["user"]["id"],
    )
    assert count == 1


async def test_disabled_account_cannot_login_and_tokens_stop_working(client: AsyncClient) -> None:
    body = await register(client, email="disabled@example.com")
    await db_execute("UPDATE users SET is_active = false WHERE email = 'disabled@example.com'")

    response = await login(client, email="disabled@example.com")
    assert response.status_code == 403
    assert error_code(response) == "account_disabled"

    me = await client.get(f"{API}/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 401
    assert error_code(me) == "account_disabled"


# --- Current user & logout -----------------------------------------------------------------


async def test_me_requires_authentication(client: AsyncClient) -> None:
    response = await client.get(f"{API}/auth/me")
    assert response.status_code == 401
    assert error_code(response) == "not_authenticated"
    assert response.headers["www-authenticate"] == 'Bearer realm="gymnexus"'


async def test_me_without_gyms(client: AsyncClient) -> None:
    body = await register(client, email="fresh@example.com", name="Fresh User")
    response = await client.get(f"{API}/auth/me", headers=bearer(body["access_token"]))
    assert response.status_code == 200
    me = response.json()
    assert me["user"]["full_name"] == "Fresh User"
    assert me["memberships"] == []
    assert me["organization"] is None


async def test_logout_revokes_access_and_refresh_tokens(client: AsyncClient) -> None:
    body = await register(client, email="bye@example.com")
    response = await client.post(f"{API}/auth/logout", headers=bearer(body["access_token"]))
    assert response.status_code == 204
    assert 'gymnexus_refresh=""' in response.headers["set-cookie"]  # cookie cleared

    me = await client.get(f"{API}/auth/me", headers=bearer(body["access_token"]))
    assert me.status_code == 401
    assert error_code(me) == "session_revoked"

    refreshed = await client.post(
        f"{API}/auth/refresh", json={"refresh_token": body["refresh_token"]}
    )
    assert refreshed.status_code == 401
    assert error_code(refreshed) == "session_revoked"


async def test_logout_only_affects_current_session(client: AsyncClient) -> None:
    first = await register(client, email="multi@example.com")
    second = (await login(client, email="multi@example.com")).json()
    await client.post(f"{API}/auth/logout", headers=bearer(first["access_token"]))

    assert (
        await client.get(f"{API}/auth/me", headers=bearer(first["access_token"]))
    ).status_code == 401
    assert (
        await client.get(f"{API}/auth/me", headers=bearer(second["access_token"]))
    ).status_code == 200


async def test_logout_all_revokes_every_session(client: AsyncClient) -> None:
    first = await register(client, email="everywhere@example.com")
    second = (await login(client, email="everywhere@example.com")).json()
    response = await client.post(f"{API}/auth/logout-all", headers=bearer(second["access_token"]))
    assert response.status_code == 204
    for token in (first["access_token"], second["access_token"]):
        me = await client.get(f"{API}/auth/me", headers=bearer(token))
        assert me.status_code == 401
        assert error_code(me) == "session_revoked"
