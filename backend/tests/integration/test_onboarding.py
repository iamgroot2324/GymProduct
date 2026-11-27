"""Owner onboarding: organization + first gym + owner membership."""

from __future__ import annotations

from httpx import AsyncClient

from app.core.rbac import Permission
from tests.integration.helpers import (
    API,
    bearer,
    db_scalar,
    error_code,
    gym_payload,
    login,
    register,
)

# Owners hold every permission defined in app.core.rbac (sorted as the API returns them).
ALL_PERMISSIONS = sorted(p.value for p in Permission)


async def test_owner_registers_onboards_logs_in_and_accesses_gym(client: AsyncClient) -> None:
    auth = await register(client, email="founder@example.com", name="Gym Founder")
    response = await client.post(
        f"{API}/onboarding",
        json={
            "organization_name": "Himalayan Fitness Pvt. Ltd.",
            "gym": gym_payload(
                "Himalayan Fitness - Thamel",
                currency="npr",
                country_code="np",
                phone="+977 1-4412345",
                email="Front.Desk@Example.com",
                city="Kathmandu",
            ),
        },
        headers=bearer(auth["access_token"]),
    )
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["organization"]["name"] == "Himalayan Fitness Pvt. Ltd."
    assert data["organization"]["owner_user_id"] == auth["user"]["id"]
    gym = data["gym"]
    assert gym["name"] == "Himalayan Fitness - Thamel"
    assert (gym["currency"], gym["country_code"], gym["timezone"]) == (
        "NPR",
        "NP",
        "Asia/Kathmandu",
    )
    assert gym["email"] == "front.desk@example.com"
    assert gym["status"] == "active"
    assert data["membership"]["role"] == "owner"
    assert data["membership"]["permissions"] == ALL_PERMISSIONS

    # A brand-new login (new session) sees the owner membership and can use the gym.
    relogin = await login(client, email="founder@example.com")
    token = relogin.json()["access_token"]
    me = (await client.get(f"{API}/auth/me", headers=bearer(token))).json()
    assert me["organization"]["id"] == data["organization"]["id"]
    assert [(m["gym"]["id"], m["role"]) for m in me["memberships"]] == [(gym["id"], "owner")]

    detail = await client.get(f"{API}/gyms/{gym['id']}", headers=bearer(token))
    assert detail.status_code == 200
    assert detail.json()["name"] == "Himalayan Fitness - Thamel"

    staff = await client.get(f"{API}/gyms/{gym['id']}/staff", headers=bearer(token))
    assert staff.status_code == 200
    assert [s["user"]["email"] for s in staff.json()["items"]] == ["founder@example.com"]

    audit = await client.get(f"{API}/gyms/{gym['id']}/audit-logs", headers=bearer(token))
    actions = {entry["action"] for entry in audit.json()["items"]}
    assert {"organization.created", "gym.created"} <= actions


async def test_onboarding_requires_authentication(client: AsyncClient) -> None:
    response = await client.post(
        f"{API}/onboarding", json={"organization_name": "Org", "gym": gym_payload()}
    )
    assert response.status_code == 401


async def test_onboarding_twice_is_rejected(client: AsyncClient) -> None:
    auth = await register(client, email="twice@example.com")
    payload = {"organization_name": "First Org", "gym": gym_payload()}
    first = await client.post(
        f"{API}/onboarding", json=payload, headers=bearer(auth["access_token"])
    )
    assert first.status_code == 201
    second = await client.post(
        f"{API}/onboarding", json=payload, headers=bearer(auth["access_token"])
    )
    assert second.status_code == 409
    assert error_code(second) == "organization_already_exists"
    assert await db_scalar("SELECT count(*) FROM gyms") == 1


async def test_onboarding_validation_errors(client: AsyncClient) -> None:
    auth = await register(client, email="invalid@example.com")
    response = await client.post(
        f"{API}/onboarding",
        json={
            "organization_name": "X",
            "gym": {
                "name": "Gym",
                "currency": "RUPEES",
                "timezone": "Mars/Olympus",
                "phone": "call me",
            },
        },
        headers=bearer(auth["access_token"]),
    )
    assert response.status_code == 422
    fields = {d["field"] for d in response.json()["error"]["details"]}
    assert fields == {"organization_name", "gym.currency", "gym.timezone", "gym.phone"}


async def test_gym_owner_can_update_profile_with_partial_payload(client: AsyncClient) -> None:
    auth = await register(client, email="editor@example.com")
    gym_id = (
        await client.post(
            f"{API}/onboarding",
            json={"organization_name": "Org", "gym": gym_payload("Old Name")},
            headers=bearer(auth["access_token"]),
        )
    ).json()["gym"]["id"]

    response = await client.patch(
        f"{API}/gyms/{gym_id}",
        json={"name": "New Name", "city": "Pokhara"},
        headers=bearer(auth["access_token"]),
    )
    assert response.status_code == 200, response.text
    assert (response.json()["name"], response.json()["city"]) == ("New Name", "Pokhara")
    assert response.json()["currency"] == "NPR"  # untouched fields are preserved

    null_name = await client.patch(
        f"{API}/gyms/{gym_id}", json={"name": None}, headers=bearer(auth["access_token"])
    )
    assert null_name.status_code == 422
    empty = await client.patch(
        f"{API}/gyms/{gym_id}", json={}, headers=bearer(auth["access_token"])
    )
    assert empty.status_code == 422
