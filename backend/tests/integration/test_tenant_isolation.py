"""Cross-tenant access denial at the API layer.

Gym A's owner/staff must not be able to read or change anything that belongs to gym B -
neither by using gym B's id directly, nor by smuggling gym B's record ids through gym A's
URLs. Responses must not even confirm that gym B exists (404, not 403).
"""

from __future__ import annotations

from httpx import AsyncClient

from tests.integration.helpers import (
    API,
    add_staff,
    bearer,
    create_owner,
    db_scalar,
    error_code,
    invite,
)


async def test_owner_cannot_access_another_gym(client: AsyncClient) -> None:
    a = await create_owner(client, "alpha")
    b = await create_owner(client, "bravo")
    b_trainer = await add_staff(client, b, role="trainer")
    b_invitation = await invite(
        client, b.token, b.gym_id, email="pending.b@example.com", role="receptionist"
    )
    b_invitation_id = b_invitation.json()["invitation"]["id"]

    gym_b = f"{API}/gyms/{b.gym_id}"
    as_a = bearer(a.token)
    attempts = {
        "read gym": await client.get(gym_b, headers=as_a),
        "update gym": await client.patch(gym_b, json={"name": "Hijacked"}, headers=as_a),
        "list staff": await client.get(f"{gym_b}/staff", headers=as_a),
        "change staff": await client.patch(
            f"{gym_b}/staff/{b_trainer.membership_id}", json={"role": "manager"}, headers=as_a
        ),
        "remove staff": await client.delete(
            f"{gym_b}/staff/{b_trainer.membership_id}", headers=as_a
        ),
        "invite": await invite(client, a.token, b.gym_id, email="spy@example.com", role="manager"),
        "list invitations": await client.get(f"{gym_b}/invitations", headers=as_a),
        "revoke invitation": await client.post(
            f"{gym_b}/invitations/{b_invitation_id}/revoke", headers=as_a
        ),
        "audit logs": await client.get(f"{gym_b}/audit-logs", headers=as_a),
    }
    for name, response in attempts.items():
        assert response.status_code == 404, f"{name}: {response.status_code} {response.text}"
        assert error_code(response) == "gym_not_found", name
        assert "Gym bravo" not in response.text, name

    # Nothing in gym B changed.
    assert await db_scalar("SELECT name FROM gyms WHERE id = :id", id=b.gym_id) == "Gym bravo"
    assert (
        await db_scalar(
            "SELECT role FROM gym_memberships WHERE id = :id", id=b_trainer.membership_id
        )
        == "trainer"
    )
    assert (
        await db_scalar("SELECT status FROM staff_invitations WHERE id = :id", id=b_invitation_id)
        == "pending"
    )
    assert (
        await db_scalar("SELECT count(*) FROM staff_invitations WHERE gym_id = :id", id=b.gym_id)
        == 2
    )


async def test_foreign_record_ids_cannot_be_used_through_own_gym(client: AsyncClient) -> None:
    """Using gym A's URL (where the caller IS authorized) with gym B's record ids."""
    a = await create_owner(client, "alpha")
    b = await create_owner(client, "bravo")
    b_trainer = await add_staff(client, b, role="trainer")
    b_invitation = await invite(
        client, b.token, b.gym_id, email="pending.b@example.com", role="trainer"
    )
    b_invitation_id = b_invitation.json()["invitation"]["id"]

    gym_a = f"{API}/gyms/{a.gym_id}"
    as_a = bearer(a.token)
    change = await client.patch(
        f"{gym_a}/staff/{b_trainer.membership_id}", json={"status": "suspended"}, headers=as_a
    )
    remove = await client.delete(f"{gym_a}/staff/{b_trainer.membership_id}", headers=as_a)
    revoke = await client.post(f"{gym_a}/invitations/{b_invitation_id}/revoke", headers=as_a)

    assert (change.status_code, error_code(change)) == (404, "staff_member_not_found")
    assert (remove.status_code, error_code(remove)) == (404, "staff_member_not_found")
    assert (revoke.status_code, error_code(revoke)) == (404, "invitation_not_found")
    assert (
        await db_scalar(
            "SELECT status FROM gym_memberships WHERE id = :id", id=b_trainer.membership_id
        )
        == "active"
    )


async def test_listings_only_contain_own_tenant_data(client: AsyncClient) -> None:
    a = await create_owner(client, "alpha")
    b = await create_owner(client, "bravo")
    await add_staff(client, a, role="trainer")
    await add_staff(client, b, role="trainer")
    await invite(client, b.token, b.gym_id, email="only.b@example.com", role="trainer")

    my_gyms = (await client.get(f"{API}/gyms", headers=bearer(a.token))).json()
    assert [m["gym"]["id"] for m in my_gyms] == [a.gym_id]

    staff = (await client.get(f"{API}/gyms/{a.gym_id}/staff", headers=bearer(a.token))).json()
    assert staff["total"] == 2
    assert all(s["user"]["email"].endswith("@example.com") for s in staff["items"])
    assert {s["user"]["email"] for s in staff["items"]} == {
        a.email,
        f"trainer.{a.gym_id[:8]}@example.com",
    }

    invitations = (
        await client.get(f"{API}/gyms/{a.gym_id}/invitations", headers=bearer(a.token))
    ).json()
    assert "only.b@example.com" not in {i["email"] for i in invitations["items"]}

    audit = (await client.get(f"{API}/gyms/{a.gym_id}/audit-logs", headers=bearer(a.token))).json()
    assert audit["items"]
    assert all(entry["details"].get("email") != "only.b@example.com" for entry in audit["items"])


async def test_staff_of_one_gym_cannot_reach_another(client: AsyncClient) -> None:
    a = await create_owner(client, "alpha")
    b = await create_owner(client, "bravo")
    a_manager = await add_staff(client, a, role="manager")
    response = await client.get(f"{API}/gyms/{b.gym_id}/staff", headers=bearer(a_manager.token))
    assert response.status_code == 404


async def test_nonexistent_gym_is_indistinguishable_from_foreign_gym(client: AsyncClient) -> None:
    a = await create_owner(client, "alpha")
    b = await create_owner(client, "bravo")
    foreign = await client.get(f"{API}/gyms/{b.gym_id}", headers=bearer(a.token))
    missing = await client.get(
        f"{API}/gyms/00000000-0000-4000-8000-000000000000", headers=bearer(a.token)
    )
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json()["error"]["message"] == missing.json()["error"]["message"]
