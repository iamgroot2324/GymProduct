"""Role-based access control within a single gym."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
import pytest_asyncio
from httpx import AsyncClient

from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    bearer,
    create_owner,
    error_code,
    invite,
)


@dataclass(frozen=True)
class Team:
    owner: Member
    manager: Member
    receptionist: Member
    trainer: Member

    def by_role(self, role: str) -> Member:
        return getattr(self, role)  # type: ignore[no-any-return]


@pytest_asyncio.fixture
async def team(client: AsyncClient) -> Team:
    owner = await create_owner(client, "team")
    return Team(
        owner=owner,
        manager=await add_staff(client, owner, role="manager"),
        receptionist=await add_staff(client, owner, role="receptionist"),
        trainer=await add_staff(client, owner, role="trainer"),
    )


# Expected HTTP status for each (role, operation). 403 = authenticated member of the gym
# whose role lacks the permission.
MATRIX = {
    "owner": {
        "read_gym": 200,
        "update_gym": 200,
        "list_staff": 200,
        "invite": 201,
        "list_invitations": 200,
        "audit": 200,
    },
    "manager": {
        "read_gym": 200,
        "update_gym": 200,
        "list_staff": 200,
        "invite": 201,
        "list_invitations": 200,
        "audit": 200,
    },
    "receptionist": {
        "read_gym": 200,
        "update_gym": 403,
        "list_staff": 200,
        "invite": 403,
        "list_invitations": 403,
        "audit": 403,
    },
    "trainer": {
        "read_gym": 200,
        "update_gym": 403,
        "list_staff": 403,
        "invite": 403,
        "list_invitations": 403,
        "audit": 403,
    },
}


@pytest.mark.parametrize("role", list(MATRIX))
async def test_permission_matrix(client: AsyncClient, team: Team, role: str) -> None:
    member = team.by_role(role)
    gym = f"{API}/gyms/{member.gym_id}"
    headers = bearer(member.token)
    actual = {
        "read_gym": (await client.get(gym, headers=headers)).status_code,
        "update_gym": (
            await client.patch(gym, json={"city": "Lalitpur"}, headers=headers)
        ).status_code,
        "list_staff": (await client.get(f"{gym}/staff", headers=headers)).status_code,
        "invite": (
            await invite(
                client, member.token, member.gym_id, email=f"new.{role}@example.com", role="trainer"
            )
        ).status_code,
        "list_invitations": (await client.get(f"{gym}/invitations", headers=headers)).status_code,
        "audit": (await client.get(f"{gym}/audit-logs", headers=headers)).status_code,
    }
    assert actual == MATRIX[role]


async def test_forbidden_response_explains_the_reason(client: AsyncClient, team: Team) -> None:
    response = await client.get(
        f"{API}/gyms/{team.trainer.gym_id}/staff", headers=bearer(team.trainer.token)
    )
    assert response.status_code == 403
    assert error_code(response) == "insufficient_permissions"
    assert "trainer" in response.json()["error"]["message"]


async def test_manager_cannot_invite_or_promote_to_manager(client: AsyncClient, team: Team) -> None:
    response = await invite(
        client, team.manager.token, team.manager.gym_id, email="m2@example.com", role="manager"
    )
    assert response.status_code == 403
    assert error_code(response) == "role_hierarchy_violation"

    promote = await client.patch(
        f"{API}/gyms/{team.manager.gym_id}/staff/{team.trainer.membership_id}",
        json={"role": "manager"},
        headers=bearer(team.manager.token),
    )
    assert promote.status_code == 403
    assert error_code(promote) == "role_hierarchy_violation"


async def test_manager_can_manage_lower_roles(client: AsyncClient, team: Team) -> None:
    response = await client.patch(
        f"{API}/gyms/{team.manager.gym_id}/staff/{team.trainer.membership_id}",
        json={"role": "receptionist"},
        headers=bearer(team.manager.token),
    )
    assert response.status_code == 200, response.text
    assert response.json()["role"] == "receptionist"


async def test_manager_cannot_touch_owner_and_nobody_can_modify_themselves(
    client: AsyncClient, team: Team
) -> None:
    staff_url = f"{API}/gyms/{team.owner.gym_id}/staff"
    on_owner = await client.patch(
        f"{staff_url}/{team.owner.membership_id}",
        json={"status": "suspended"},
        headers=bearer(team.manager.token),
    )
    assert on_owner.status_code == 403
    assert error_code(on_owner) == "role_hierarchy_violation"

    remove_owner = await client.delete(
        f"{staff_url}/{team.owner.membership_id}", headers=bearer(team.manager.token)
    )
    assert remove_owner.status_code == 403

    on_self = await client.patch(
        f"{staff_url}/{team.owner.membership_id}",
        json={"role": "manager"},
        headers=bearer(team.owner.token),
    )
    assert on_self.status_code == 403
    assert error_code(on_self) == "cannot_modify_self"


async def test_owner_promotes_trainer_and_new_role_takes_effect(
    client: AsyncClient, team: Team
) -> None:
    trainer_staff_url = f"{API}/gyms/{team.trainer.gym_id}/staff"
    before = await client.get(trainer_staff_url, headers=bearer(team.trainer.token))
    assert before.status_code == 403

    promote = await client.patch(
        f"{trainer_staff_url}/{team.trainer.membership_id}",
        json={"role": "manager"},
        headers=bearer(team.owner.token),
    )
    assert promote.status_code == 200
    # Permissions are resolved from the database on every request, so the existing
    # access token immediately reflects the new role.
    after = await client.get(trainer_staff_url, headers=bearer(team.trainer.token))
    assert after.status_code == 200


async def test_suspended_and_removed_staff_lose_access(client: AsyncClient, team: Team) -> None:
    gym_url = f"{API}/gyms/{team.receptionist.gym_id}"
    member_url = f"{gym_url}/staff/{team.receptionist.membership_id}"

    suspend = await client.patch(
        member_url, json={"status": "suspended"}, headers=bearer(team.owner.token)
    )
    assert suspend.status_code == 200
    blocked = await client.get(gym_url, headers=bearer(team.receptionist.token))
    assert blocked.status_code == 403
    assert error_code(blocked) == "membership_suspended"
    me = (await client.get(f"{API}/auth/me", headers=bearer(team.receptionist.token))).json()
    assert me["memberships"][0]["status"] == "suspended"
    assert me["memberships"][0]["permissions"] == []

    reactivate = await client.patch(
        member_url, json={"status": "active"}, headers=bearer(team.owner.token)
    )
    assert reactivate.status_code == 200
    assert (await client.get(gym_url, headers=bearer(team.receptionist.token))).status_code == 200

    removed = await client.delete(member_url, headers=bearer(team.manager.token))
    assert removed.status_code == 204
    gone = await client.get(gym_url, headers=bearer(team.receptionist.token))
    assert gone.status_code == 404

    audit = await client.get(f"{gym_url}/audit-logs", headers=bearer(team.owner.token))
    actions = [entry["action"] for entry in audit.json()["items"]]
    assert actions.count("staff.updated") == 2
    assert "staff.removed" in actions


async def test_staff_update_validation(client: AsyncClient, team: Team) -> None:
    url = f"{API}/gyms/{team.owner.gym_id}/staff/{team.trainer.membership_id}"
    for payload in ({}, {"role": "owner"}, {"status": "deleted"}):
        response = await client.patch(url, json=payload, headers=bearer(team.owner.token))
        assert response.status_code == 422, payload
