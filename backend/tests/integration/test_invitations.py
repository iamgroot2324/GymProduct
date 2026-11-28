"""Staff invitations: creation, delivery, preview, acceptance, expiry and revocation."""

from __future__ import annotations

from httpx import AsyncClient

from app.core.security import hash_opaque_token
from tests.integration.conftest import ApiFactory
from tests.integration.helpers import (
    API,
    RecordingEmailSender,
    bearer,
    create_owner,
    db_execute,
    db_scalar,
    error_code,
    invite,
    register,
    token_from_invite_url,
)


async def _accept(client: AsyncClient, access_token: str, invite_token: str):  # type: ignore[no-untyped-def]
    return await client.post(
        f"{API}/invitations/accept", json={"token": invite_token}, headers=bearer(access_token)
    )


async def test_full_invitation_flow_assigns_role(client: AsyncClient) -> None:
    owner = await create_owner(client, "inv")
    created = await invite(
        client, owner.token, owner.gym_id, email="Coach@Example.com", role="trainer"
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["email_delivery"] == "disabled"  # SMTP is not configured in tests
    assert body["invite_url"].startswith("http://localhost:3000/invite?token=")
    invitation = body["invitation"]
    assert (invitation["email"], invitation["role"], invitation["status"]) == (
        "coach@example.com",
        "trainer",
        "pending",
    )
    assert invitation["invited_by"]["id"] == owner.user_id
    token = token_from_invite_url(body["invite_url"])

    # Only the hash is stored.
    stored = await db_scalar("SELECT token_hash FROM staff_invitations")
    assert stored == hash_opaque_token(token) and token not in stored

    # Anyone holding the link can preview it without signing in.
    preview = await client.post(f"{API}/invitations/preview", json={"token": token})
    assert preview.status_code == 200
    assert preview.json()["gym"]["name"] == "Gym inv"
    assert preview.json()["role"] == "trainer"
    assert preview.json()["invited_by_name"] == "Owner INV"

    invitee = await register(client, email="coach@example.com", name="Coach Carter")
    accepted = await _accept(client, invitee["access_token"], token)
    assert accepted.status_code == 200, accepted.text
    membership = accepted.json()["membership"]
    assert membership["role"] == "trainer"
    assert membership["gym"]["id"] == owner.gym_id
    # Milestone 4 added attendance:read (who is in the gym, visit history) for trainers.
    assert membership["permissions"] == [
        "ai:use",
        "attendance:read",
        "exercises:manage",
        "exercises:read",
        "gym:read",
        "members:read",
        "plans:read",
        "sessions:manage",
        "sessions:read",
        "workouts:manage",
        "workouts:read",
    ]

    me = (await client.get(f"{API}/auth/me", headers=bearer(invitee["access_token"]))).json()
    assert [(m["gym"]["id"], m["role"]) for m in me["memberships"]] == [(owner.gym_id, "trainer")]

    listed = await client.get(f"{API}/gyms/{owner.gym_id}/invitations", headers=bearer(owner.token))
    assert listed.json()["items"][0]["status"] == "accepted"

    again = await _accept(client, invitee["access_token"], token)
    assert again.status_code == 410
    assert error_code(again) == "invitation_already_accepted"


async def test_invitation_email_is_sent_when_smtp_is_configured(make_api: ApiFactory) -> None:
    app, client = await make_api()
    recorder = RecordingEmailSender()
    app.state.email_sender = recorder
    owner = await create_owner(client, "mail")

    created = await invite(
        client, owner.token, owner.gym_id, email="desk@example.com", role="receptionist"
    )
    assert created.status_code == 201
    assert created.json()["email_delivery"] == "queued"
    assert len(recorder.sent) == 1
    message = recorder.sent[0]
    assert message.to == "desk@example.com"
    assert "Gym mail" in message.subject
    assert created.json()["invite_url"] in message.text_body


async def test_invitation_email_escapes_html(make_api: ApiFactory) -> None:
    app, client = await make_api()
    recorder = RecordingEmailSender()
    app.state.email_sender = recorder
    owner = await create_owner(client, "xss")
    await client.patch(
        f"{API}/gyms/{owner.gym_id}", json={"name": "<b>Evil</b> Gym"}, headers=bearer(owner.token)
    )
    await invite(client, owner.token, owner.gym_id, email="x@example.com", role="trainer")
    assert recorder.sent[0].html_body is not None
    assert "<b>Evil</b>" not in recorder.sent[0].html_body
    assert "&lt;b&gt;Evil&lt;/b&gt;" in recorder.sent[0].html_body


async def test_accept_requires_matching_email(client: AsyncClient) -> None:
    owner = await create_owner(client, "match")
    created = await invite(
        client, owner.token, owner.gym_id, email="right@example.com", role="trainer"
    )
    token = token_from_invite_url(created.json()["invite_url"])
    stranger = await register(client, email="wrong@example.com")

    response = await _accept(client, stranger["access_token"], token)
    assert response.status_code == 403
    assert error_code(response) == "invitation_email_mismatch"
    assert await db_scalar("SELECT count(*) FROM gym_memberships") == 1  # owner only


async def test_accept_requires_authentication(client: AsyncClient) -> None:
    owner = await create_owner(client, "anon")
    created = await invite(
        client, owner.token, owner.gym_id, email="who@example.com", role="trainer"
    )
    token = token_from_invite_url(created.json()["invite_url"])
    response = await client.post(f"{API}/invitations/accept", json={"token": token})
    assert response.status_code == 401


async def test_expired_invitation_cannot_be_accepted(client: AsyncClient) -> None:
    owner = await create_owner(client, "exp")
    created = await invite(
        client, owner.token, owner.gym_id, email="late@example.com", role="trainer"
    )
    token = token_from_invite_url(created.json()["invite_url"])
    await db_execute(
        "UPDATE staff_invitations SET created_at = now() - interval '4 days', "
        "expires_at = now() - interval '1 day'"
    )
    preview = await client.post(f"{API}/invitations/preview", json={"token": token})
    assert preview.status_code == 200
    assert preview.json()["status"] == "expired"

    invitee = await register(client, email="late@example.com")
    response = await _accept(client, invitee["access_token"], token)
    assert response.status_code == 410
    assert error_code(response) == "invitation_expired"
    assert await db_scalar("SELECT status FROM staff_invitations") == "expired"

    # An expired invitation no longer blocks re-inviting the same person.
    again = await invite(
        client, owner.token, owner.gym_id, email="late@example.com", role="trainer"
    )
    assert again.status_code == 201


async def test_revoked_invitation_cannot_be_accepted(client: AsyncClient) -> None:
    owner = await create_owner(client, "rev")
    created = await invite(
        client, owner.token, owner.gym_id, email="nope@example.com", role="trainer"
    )
    invitation_id = created.json()["invitation"]["id"]
    token = token_from_invite_url(created.json()["invite_url"])

    revoked = await client.post(
        f"{API}/gyms/{owner.gym_id}/invitations/{invitation_id}/revoke", headers=bearer(owner.token)
    )
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"

    invitee = await register(client, email="nope@example.com")
    response = await _accept(client, invitee["access_token"], token)
    assert response.status_code == 410
    assert error_code(response) == "invitation_revoked"

    twice = await client.post(
        f"{API}/gyms/{owner.gym_id}/invitations/{invitation_id}/revoke", headers=bearer(owner.token)
    )
    assert twice.status_code == 409
    assert error_code(twice) == "invitation_not_pending"


async def test_duplicate_pending_invitation_and_existing_member(client: AsyncClient) -> None:
    owner = await create_owner(client, "dupe")
    first = await invite(
        client, owner.token, owner.gym_id, email="twice@example.com", role="trainer"
    )
    assert first.status_code == 201
    second = await invite(
        client, owner.token, owner.gym_id, email="TWICE@example.com", role="manager"
    )
    assert second.status_code == 409
    assert error_code(second) == "invitation_already_pending"

    self_invite = await invite(client, owner.token, owner.gym_id, email=owner.email, role="manager")
    assert self_invite.status_code == 409
    assert error_code(self_invite) == "already_member"


async def test_invalid_invitation_token(client: AsyncClient) -> None:
    response = await client.post(f"{API}/invitations/preview", json={"token": "z" * 43})
    assert response.status_code == 404
    assert error_code(response) == "invitation_not_found"


async def test_owner_role_cannot_be_granted_by_invitation(client: AsyncClient) -> None:
    owner = await create_owner(client, "own")
    for role in ("owner", "member", "superadmin"):
        response = await invite(client, owner.token, owner.gym_id, email="x@example.com", role=role)
        assert response.status_code == 422, role
        assert response.json()["error"]["details"][0]["field"] == "role"


async def test_invitation_list_filters_by_status(client: AsyncClient) -> None:
    owner = await create_owner(client, "list")
    await invite(client, owner.token, owner.gym_id, email="a@example.com", role="trainer")
    created = await invite(client, owner.token, owner.gym_id, email="b@example.com", role="trainer")
    await client.post(
        f"{API}/gyms/{owner.gym_id}/invitations/{created.json()['invitation']['id']}/revoke",
        headers=bearer(owner.token),
    )
    url = f"{API}/gyms/{owner.gym_id}/invitations"
    pending = (
        await client.get(url, params={"status": "pending"}, headers=bearer(owner.token))
    ).json()
    revoked = (
        await client.get(url, params={"status": "revoked"}, headers=bearer(owner.token))
    ).json()
    everything = (await client.get(url, headers=bearer(owner.token))).json()
    assert [i["email"] for i in pending["items"]] == ["a@example.com"]
    assert [i["email"] for i in revoked["items"]] == ["b@example.com"]
    assert everything["total"] == 2
