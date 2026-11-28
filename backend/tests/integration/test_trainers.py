"""Trainer management (Milestone 5, stage 2): profiles, invitations and account linking,
status, availability, time off, member links, statistics, RBAC and tenant isolation."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient

from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    bearer,
    create_member,
    create_owner,
    db_execute,
    db_scalar,
    error_code,
    register,
    token_from_invite_url,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def url(actor: Member, path: str) -> str:
    return f"{API}/gyms/{actor.gym_id}{path}"


async def new_trainer(client: AsyncClient, owner: Member, **fields: Any) -> dict[str, Any]:
    payload = {"full_name": "Ravi Thapa", "email": f"t{uuid.uuid4().hex[:8]}@example.com"}
    payload.update(fields)
    resp = await client.post(url(owner, "/trainers"), json=payload, headers=bearer(owner.token))
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


async def new_member(client: AsyncClient, owner: Member, name: str = "Asha") -> dict[str, Any]:
    phone = f"+977 98{uuid.uuid4().int % 10**8:08d}"
    return await create_member(client, owner, full_name=name, phone=phone)


async def accept_as(client: AsyncClient, invite_url: str, email: str) -> tuple[Any, str]:
    auth = await register(client, email=email, name="Trainer Person")
    resp = await client.post(
        f"{API}/invitations/accept",
        json={"token": token_from_invite_url(invite_url)},
        headers=bearer(auth["access_token"]),
    )
    return resp, auth["access_token"]


async def trainer_login(client: AsyncClient, owner: Member) -> tuple[dict[str, Any], str]:
    """Create a profile, invite it and accept: returns the profile and the trainer's token."""
    trainer = await new_trainer(client, owner)
    invited = await client.post(
        url(owner, f"/trainers/{trainer['id']}/invitation"), headers=bearer(owner.token)
    )
    assert invited.status_code == 201, invited.text
    accepted, token = await accept_as(client, invited.json()["invite_url"], trainer["email"])
    assert accepted.status_code == 200, accepted.text
    return trainer, token


# --- Profiles -----------------------------------------------------------------------------------


async def test_create_view_update_list_and_validation(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    h = bearer(owner.token)
    created = await new_trainer(
        client,
        owner,
        full_name="  Ravi   Thapa ",
        email="Ravi@Example.com",
        phone="+977 9841000000",
        specializations=["Strength", "strength", "Mobility"],
        qualifications=[{"name": "ACE CPT", "issuer": "ACE", "year": 2020}],
        experience_years=6,
        bio="Coach",
        joining_date="2025-02-01",
    )
    assert created["full_name"] == "Ravi Thapa"
    assert created["email"] == "ravi@example.com"
    assert created["specializations"] == ["Strength", "Mobility"]
    assert created["qualifications"][0]["kind"] == "certification"
    assert created["employment_status"] == "active"
    assert created["account"]["state"] == "not_linked"

    dup = await client.post(
        url(owner, "/trainers"), json={"full_name": "X", "email": "ravi@example.com"}, headers=h
    )
    assert dup.status_code == 409 and error_code(dup) == "trainer_email_taken"
    for bad in (
        {"full_name": "X", "email": "x@example.com", "experience_years": 99},
        {"full_name": "X", "email": "x@example.com", "phone": "call me"},
        {"full_name": "X", "email": "not-an-email"},
        {"full_name": "X", "email": "x@example.com", "gym_id": owner.gym_id},
        {"full_name": "X", "email": "x@example.com", "specializations": ["a"] * 21},
    ):
        resp = await client.post(url(owner, "/trainers"), json=bad, headers=h)
        assert resp.status_code == 422, bad

    patched = await client.patch(
        url(owner, f"/trainers/{created['id']}"),
        json={"bio": None, "experience_years": 7, "specializations": None},
        headers=h,
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["bio"] is None and body["experience_years"] == 7 and body["specializations"] == []

    await new_trainer(client, owner, full_name="Anita Rai", specializations=["Yoga"])
    await new_trainer(client, owner, full_name="Bikash KC", specializations=["Boxing"])
    listing = (await client.get(url(owner, "/trainers?sort=-name&limit=2"), headers=h)).json()
    assert listing["total"] == 3
    assert [t["full_name"] for t in listing["items"]] == ["Ravi Thapa", "Bikash KC"]
    yoga = (await client.get(url(owner, "/trainers?specialization=yog"), headers=h)).json()
    assert [t["full_name"] for t in yoga["items"]] == ["Anita Rai"]
    search = (await client.get(url(owner, "/trainers?q=ravi%40"), headers=h)).json()
    assert search["total"] == 1

    photo = await client.put(
        url(owner, f"/trainers/{created['id']}/photo"),
        files={"file": ("p.png", PNG, "image/png")},
        headers=h,
    )
    assert photo.status_code == 200 and photo.json()["has_photo"] is True
    bad_photo = await client.put(
        url(owner, f"/trainers/{created['id']}/photo"),
        files={"file": ("p.png", b"GIF89a....", "image/png")},
        headers=h,
    )
    assert bad_photo.status_code == 422 and error_code(bad_photo) == "invalid_photo"
    got = await client.get(url(owner, f"/trainers/{created['id']}/photo"), headers=h)
    assert got.status_code == 200 and got.headers["content-type"] == "image/png"


# --- Invitations & account linking --------------------------------------------------------------


async def test_invitation_links_the_account_and_enforces_rules(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    h = bearer(owner.token)
    trainer = await new_trainer(client, owner, email="coach@example.com")
    invited = await client.post(url(owner, f"/trainers/{trainer['id']}/invitation"), headers=h)
    assert invited.status_code == 201, invited.text
    profile = (await client.get(url(owner, f"/trainers/{trainer['id']}"), headers=h)).json()
    assert profile["account"]["state"] == "invited"
    again = await client.post(url(owner, f"/trainers/{trainer['id']}/invitation"), headers=h)
    assert again.status_code == 409 and error_code(again) == "invitation_already_pending"

    # Another email cannot accept it.
    wrong, _ = await accept_as(client, invited.json()["invite_url"], "intruder@example.com")
    assert wrong.status_code == 403 and error_code(wrong) == "invitation_email_mismatch"

    accepted, token = await accept_as(client, invited.json()["invite_url"], "coach@example.com")
    assert accepted.status_code == 200 and accepted.json()["membership"]["role"] == "trainer"
    profile = (await client.get(url(owner, f"/trainers/{trainer['id']}"), headers=h)).json()
    assert profile["account"] == {
        "state": "linked",
        "membership_status": "active",
        "invitation_status": None,
        "invitation_expires_at": None,
    }
    me = await client.get(url(owner, "/me/trainer"), headers=bearer(token))
    assert me.status_code == 200 and me.json()["trainer"]["id"] == trainer["id"]

    # Reusing the token fails; a linked trainer cannot be invited again or change email.
    auth2 = await register(client, email="other@example.com", name="Other")
    reused = await client.post(
        f"{API}/invitations/accept",
        json={"token": token_from_invite_url(invited.json()["invite_url"])},
        headers=bearer(auth2["access_token"]),
    )
    assert reused.status_code == 410 and error_code(reused) == "invitation_already_accepted"
    relink = await client.post(url(owner, f"/trainers/{trainer['id']}/invitation"), headers=h)
    assert relink.status_code == 409 and error_code(relink) == "trainer_account_already_linked"
    email_change = await client.patch(
        url(owner, f"/trainers/{trainer['id']}"), json={"email": "new@example.com"}, headers=h
    )
    assert email_change.status_code == 409 and error_code(email_change) == "trainer_email_locked"
    linked = await db_scalar(
        "SELECT count(*) FROM audit_logs WHERE action = 'trainer.account_linked'"
    )
    assert linked == 1


async def test_expired_invitation_cannot_link(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    trainer = await new_trainer(client, owner, email="late@example.com")
    invited = await client.post(
        url(owner, f"/trainers/{trainer['id']}/invitation"), headers=bearer(owner.token)
    )
    await db_execute(
        "UPDATE staff_invitations SET created_at = now() - interval '2 minutes', "
        "expires_at = now() - interval '1 minute' "
        "WHERE email = 'late@example.com'"
    )
    resp, _ = await accept_as(client, invited.json()["invite_url"], "late@example.com")
    assert resp.status_code == 410 and error_code(resp) == "invitation_expired"
    profile = (
        await client.get(url(owner, f"/trainers/{trainer['id']}"), headers=bearer(owner.token))
    ).json()
    assert profile["account"]["state"] == "not_linked"
    assert profile["account"]["invitation_status"] == "expired"
    # A new invitation can be sent after expiry.
    again = await client.post(
        url(owner, f"/trainers/{trainer['id']}/invitation"), headers=bearer(owner.token)
    )
    assert again.status_code == 201


async def test_existing_logins_link_on_create_only_for_trainers(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    staff_trainer = await add_staff(client, owner, role="trainer")
    desk = await add_staff(client, owner, role="receptionist")
    linked = await new_trainer(client, owner, email=staff_trainer.email)
    assert linked["account"]["state"] == "linked"
    me = await client.get(url(owner, "/me/trainer"), headers=bearer(staff_trainer.token))
    assert me.status_code == 200
    other = await client.post(
        url(owner, "/trainers"),
        json={"full_name": "Desk", "email": desk.email},
        headers=bearer(owner.token),
    )
    assert other.status_code == 409 and error_code(other) == "email_belongs_to_other_role"
    # A plain staff-page trainer invitation links a profile with the same email on accept.
    profile = await new_trainer(client, owner, email="later@example.com")
    staff_invite = await client.post(
        url(owner, "/invitations"),
        json={"email": "later@example.com", "role": "trainer"},
        headers=bearer(owner.token),
    )
    accepted, _ = await accept_as(client, staff_invite.json()["invite_url"], "later@example.com")
    assert accepted.status_code == 200
    got = await client.get(url(owner, f"/trainers/{profile['id']}"), headers=bearer(owner.token))
    assert got.json()["account"]["state"] == "linked"


# --- Status -------------------------------------------------------------------------------------


async def test_status_changes_sync_login_and_keep_history(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    h = bearer(owner.token)
    trainer, token = await trainer_login(client, owner)
    member = await new_member(client, owner)
    await client.post(
        url(owner, f"/trainers/{trainer['id']}/members"),
        json={"member_id": member["id"]},
        headers=h,
    )
    status_url = url(owner, f"/trainers/{trainer['id']}/status")

    no_reason = await client.post(status_url, json={"status": "suspended"}, headers=h)
    assert no_reason.status_code == 422
    suspended = await client.post(
        status_url, json={"status": "suspended", "reason": "Pending review"}, headers=h
    )
    assert suspended.status_code == 200
    assert suspended.json()["account"]["membership_status"] == "suspended"
    blocked = await client.get(url(owner, "/me/trainer"), headers=bearer(token))
    assert blocked.status_code == 403 and error_code(blocked) == "membership_suspended"
    same = await client.post(status_url, json={"status": "suspended", "reason": "again"}, headers=h)
    assert same.status_code == 409 and error_code(same) == "trainer_status_unchanged"

    active = await client.post(status_url, json={"status": "active"}, headers=h)
    assert active.status_code == 200
    assert (await client.get(url(owner, "/me/trainer"), headers=bearer(token))).status_code == 200

    inactive = await client.post(
        status_url, json={"status": "inactive", "reason": "Left the gym"}, headers=h
    )
    assert inactive.status_code == 200 and inactive.json()["active_members"] == 0
    links = await client.get(
        url(owner, f"/trainers/{trainer['id']}/members?include_ended=true"), headers=h
    )
    assert links.json()["items"][0]["end_reason"] == "Trainer deactivated"

    history = (
        await client.get(url(owner, f"/trainers/{trainer['id']}/status-history"), headers=h)
    ).json()
    assert [(e["from_status"], e["to_status"]) for e in history] == [
        ("active", "inactive"),
        ("suspended", "active"),
        ("active", "suspended"),
        (None, "active"),
    ]
    assert history[0]["reason"] == "Left the gym" and history[0]["actor_name"]
    audits = await db_scalar(
        "SELECT count(*) FROM audit_logs WHERE action = 'trainer.status_changed'"
    )
    assert audits == 3
    # The runtime role cannot rewrite status history (no UPDATE/DELETE policy).
    assert await db_scalar("SELECT count(*) FROM trainer_status_events") == 4


# --- Availability & time off --------------------------------------------------------------------


async def test_availability_and_time_off_validation_and_self_service(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    h = bearer(owner.token)
    trainer, token = await trainer_login(client, owner)
    _other, other_token = await trainer_login(client, owner)
    desk = await add_staff(client, owner, role="receptionist")
    avail = url(owner, f"/trainers/{trainer['id']}/availability")

    ok = await client.put(
        avail,
        json={
            "slots": [
                {"weekday": 1, "start_time": "06:00", "end_time": "10:00"},
                {"weekday": 1, "start_time": "16:00", "end_time": "20:00"},
                {"weekday": 3, "start_time": "06:00", "end_time": "12:30"},
            ]
        },
        headers=h,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["timezone"] and len(ok.json()["slots"]) == 3
    for slots in (
        [
            {"weekday": 2, "start_time": "06:00", "end_time": "10:00"},
            {"weekday": 2, "start_time": "09:00", "end_time": "11:00"},
        ],
        [{"weekday": 2, "start_time": "10:00", "end_time": "09:00"}],
        [{"weekday": 8, "start_time": "06:00", "end_time": "07:00"}],
        [{"weekday": 2, "start_time": "06:03", "end_time": "07:00"}],
        [{"weekday": 2, "start_time": "06:00+05:45", "end_time": "07:00+05:45"}],
    ):
        bad = await client.put(avail, json={"slots": slots}, headers=h)
        assert bad.status_code == 422, slots

    # The trainer edits their own hours; others cannot.
    mine = await client.put(
        avail,
        json={"slots": [{"weekday": 5, "start_time": "07:00", "end_time": "09:00"}]},
        headers=bearer(token),
    )
    assert mine.status_code == 200 and len(mine.json()["slots"]) == 1
    for intruder in (other_token, desk.token):
        denied = await client.put(avail, json={"slots": []}, headers=bearer(intruder))
        assert denied.status_code == 403
    peek = await client.get(url(owner, f"/trainers/{trainer['id']}"), headers=bearer(other_token))
    assert peek.status_code == 403
    assert (await client.get(avail, headers=bearer(desk.token))).status_code == 200

    off = url(owner, f"/trainers/{trainer['id']}/time-off")
    start = datetime.now(UTC) + timedelta(days=3)
    period = {
        "starts_at": start.isoformat(),
        "ends_at": (start + timedelta(days=2)).isoformat(),
        "reason": "Workshop",
    }
    created = await client.post(off, json=period, headers=bearer(token))
    assert created.status_code == 201, created.text
    overlap = await client.post(
        off,
        json={
            "starts_at": (start + timedelta(days=1)).isoformat(),
            "ends_at": (start + timedelta(days=4)).isoformat(),
        },
        headers=h,
    )
    assert overlap.status_code == 409 and error_code(overlap) == "time_off_overlap"
    naive = await client.post(
        off, json={"starts_at": "2030-01-01T10:00:00", "ends_at": "2030-01-02T10:00:00"}, headers=h
    )
    assert naive.status_code == 422
    past = await client.post(
        off,
        json={"starts_at": "2020-01-01T10:00:00Z", "ends_at": "2020-01-02T10:00:00Z"},
        headers=h,
    )
    assert past.status_code == 409 and error_code(past) == "time_off_in_past"
    denied = await client.post(off, json=period, headers=bearer(other_token))
    assert denied.status_code == 403
    listed = (await client.get(off, headers=h)).json()
    assert [p["reason"] for p in listed] == ["Workshop"]
    removed = await client.delete(f"{off}/{created.json()['id']}", headers=h)
    assert removed.status_code == 204
    assert (await client.get(off, headers=h)).json() == []


# --- Member links -------------------------------------------------------------------------------


async def test_member_links_validate_gym_status_and_authorization(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    rival = await create_owner(client, "bravo")
    h = bearer(owner.token)
    trainer, token = await trainer_login(client, owner)
    other, other_token = await trainer_login(client, owner)
    member = await new_member(client, owner, "Asha")
    foreign = await new_member(client, rival, "Foreign")
    members_url = url(owner, f"/trainers/{trainer['id']}/members")

    linked = await client.post(members_url, json={"member_id": member["id"]}, headers=h)
    assert linked.status_code == 201, linked.text
    assert set(linked.json()["member"]) == {"id", "member_code", "full_name", "status", "has_photo"}
    dup = await client.post(members_url, json={"member_id": member["id"]}, headers=h)
    assert dup.status_code == 409 and error_code(dup) == "member_already_linked"
    cross = await client.post(members_url, json={"member_id": foreign["id"]}, headers=h)
    assert cross.status_code == 404 and error_code(cross) == "member_not_found"
    by_trainer = await client.post(
        members_url, json={"member_id": member["id"]}, headers=bearer(token)
    )
    assert by_trainer.status_code == 403

    # The trainer sees their own members, not another trainer's.
    own = await client.get(members_url, headers=bearer(token))
    assert own.status_code == 200 and own.json()["total"] == 1
    theirs = await client.get(members_url, headers=bearer(other_token))
    assert theirs.status_code == 403

    end_url = f"{members_url}/{linked.json()['id']}/end"
    assert (await client.post(end_url, json={}, headers=h)).status_code == 422
    ended = await client.post(end_url, json={"reason": "Goal reached"}, headers=h)
    assert ended.status_code == 200 and ended.json()["status"] == "ended"
    again = await client.post(end_url, json={"reason": "Goal reached"}, headers=h)
    assert again.status_code == 409
    # Re-linking after ending keeps both rows in history.
    assert (
        await client.post(members_url, json={"member_id": member["id"]}, headers=h)
    ).status_code == 201
    history = await client.get(
        url(owner, f"/members/{member['id']}/trainers?include_ended=true"), headers=h
    )
    assert [row["status"] for row in history.json()] == ["active", "ended"]

    await client.post(
        url(owner, f"/trainers/{other['id']}/status"),
        json={"status": "suspended", "reason": "Review"},
        headers=h,
    )
    inactive = await client.post(
        url(owner, f"/trainers/{other['id']}/members"), json={"member_id": member["id"]}, headers=h
    )
    assert inactive.status_code == 409 and error_code(inactive) == "trainer_not_active"


# --- RBAC & tenant isolation --------------------------------------------------------------------


async def test_role_permissions_and_cross_gym_access(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    rival = await create_owner(client, "bravo")
    manager = await add_staff(client, owner, role="manager")
    desk = await add_staff(client, owner, role="receptionist")
    trainer, token = await trainer_login(client, owner)
    payload = {"full_name": "New", "email": "new.trainer@example.com"}

    assert (
        await client.post(url(owner, "/trainers"), json=payload, headers=bearer(manager.token))
    ).status_code == 201
    assert (
        await client.get(url(owner, "/trainers"), headers=bearer(desk.token))
    ).status_code == 200
    for denied in (
        client.post(url(owner, "/trainers"), json=payload, headers=bearer(desk.token)),
        client.get(url(owner, "/trainers"), headers=bearer(token)),
        client.patch(
            url(owner, f"/trainers/{trainer['id']}"), json={"bio": "x"}, headers=bearer(token)
        ),
        client.post(
            url(owner, f"/trainers/{trainer['id']}/status"),
            json={"status": "inactive", "reason": "nope"},
            headers=bearer(desk.token),
        ),
    ):
        resp = await denied
        assert resp.status_code == 403, resp.text
    # The trainer reads their own profile.
    own = await client.get(url(owner, f"/trainers/{trainer['id']}"), headers=bearer(token))
    assert own.status_code == 200

    # Another gym's owner: the gym id is not theirs (404), and ids from it do not resolve.
    foreign = await client.get(
        url(owner, f"/trainers/{trainer['id']}"), headers=bearer(rival.token)
    )
    assert foreign.status_code == 404 and error_code(foreign) == "gym_not_found"
    for method, path in (
        ("GET", f"/trainers/{trainer['id']}"),
        ("PATCH", f"/trainers/{trainer['id']}"),
        ("GET", f"/trainers/{trainer['id']}/availability"),
        ("GET", f"/trainers/{trainer['id']}/dashboard"),
    ):
        resp = await client.request(
            method,
            url(rival, path),
            json={"bio": "x"} if method == "PATCH" else None,
            headers=bearer(rival.token),
        )
        assert resp.status_code == 404 and error_code(resp) == "trainer_not_found", path
    assert (await client.get(url(rival, "/trainers"), headers=bearer(rival.token))).json()[
        "total"
    ] == 0
    no_profile = await client.get(url(owner, "/me/trainer"), headers=bearer(owner.token))
    assert no_profile.status_code == 404 and error_code(no_profile) == "trainer_profile_not_found"


# --- Statistics ---------------------------------------------------------------------------------


async def test_dashboard_statistics(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    h = bearer(owner.token)
    trainer, token = await trainer_login(client, owner)
    members = [await new_member(client, owner, f"M{i}") for i in range(3)]
    for m in members[:2]:
        await client.post(
            url(owner, f"/trainers/{trainer['id']}/members"), json={"member_id": m["id"]}, headers=h
        )
    await client.put(
        url(owner, f"/trainers/{trainer['id']}/availability"),
        json={"slots": [{"weekday": 1, "start_time": "06:00", "end_time": "10:30"}]},
        headers=h,
    )
    now = datetime.now(UTC).replace(microsecond=0)
    sessions = [
        (members[0], now + timedelta(days=1), "scheduled"),
        (members[1], now + timedelta(days=2), "scheduled"),
        (members[0], now + timedelta(days=10), "scheduled"),
        (members[1], now - timedelta(days=3), "completed"),
        (members[2], now - timedelta(days=4), "no_show"),
        (members[0], now - timedelta(days=60), "completed"),
    ]
    for member, start, status in sessions:
        await db_execute(
            "INSERT INTO training_sessions (id, gym_id, trainer_id, member_id, starts_at, ends_at,"
            " status) VALUES (gen_random_uuid(), :gym, :trainer, :member, :start, :end, :status)",
            gym=owner.gym_id,
            trainer=trainer["id"],
            member=member["id"],
            start=start,
            end=start + timedelta(minutes=90),
            status=status,
        )
    dash = (await client.get(url(owner, "/me/trainer"), headers=bearer(token))).json()
    assert dash["stats"] == {
        "employment_status": "active",
        "active_members": 2,
        "upcoming_sessions": 3,
        "sessions_next_7_days": 2,
        "booked_hours_next_7_days": 3.0,
        "completed_sessions_30_days": 1,
        "no_show_sessions_30_days": 1,
        "cancelled_sessions_30_days": 0,
        "completed_sessions_total": 2,
        "active_workout_assignments": 0,
        "weekly_available_hours": 4.5,
    }
    assert [s["member_name"] for s in dash["next_sessions"]] == ["M0", "M1", "M0"]
    managed = await client.get(url(owner, f"/trainers/{trainer['id']}/dashboard"), headers=h)
    assert managed.json()["stats"] == dash["stats"]


# --- Staff page vs trainer profile (final-verification regression) ------------------------------


async def test_staff_page_changes_keep_trainer_login_and_profile_in_sync(
    client: AsyncClient,
) -> None:
    owner = await create_owner(client, "alpha")
    h = bearer(owner.token)
    trainer, token = await trainer_login(client, owner)
    membership_id = (await client.get(url(owner, "/staff"), headers=h)).json()["items"]
    staff_row = next(s for s in membership_id if s["user"]["email"] == trainer["email"])
    staff_url = url(owner, f"/staff/{staff_row['id']}")
    profile_url = url(owner, f"/trainers/{trainer['id']}")

    # Suspending the login on the staff page suspends the profile (no bookings, history kept).
    suspended = await client.patch(staff_url, json={"status": "suspended"}, headers=h)
    assert suspended.status_code == 200, suspended.text
    profile = (await client.get(profile_url, headers=h)).json()
    assert profile["employment_status"] == "suspended"
    assert profile["account"]["membership_status"] == "suspended"
    history = (await client.get(f"{profile_url}/status-history", headers=h)).json()
    assert history[0]["reason"] == "Login suspended from the staff page"

    # Reactivating only the login is refused: the profile decides.
    refused = await client.patch(staff_url, json={"status": "active"}, headers=h)
    assert refused.status_code == 409 and error_code(refused) == "trainer_profile_not_active"
    assert (await client.get(url(owner, "/me/trainer"), headers=bearer(token))).status_code == 403
    await client.post(f"{profile_url}/status", json={"status": "active"}, headers=h)
    assert (await client.get(url(owner, "/me/trainer"), headers=bearer(token))).status_code == 200

    # An active trainer's login cannot silently change role.
    role = await client.patch(staff_url, json={"role": "receptionist"}, headers=h)
    assert role.status_code == 409 and error_code(role) == "trainer_profile_linked"

    # Removing the trainer from staff deactivates and unlinks the profile.
    removed = await client.delete(staff_url, headers=h)
    assert removed.status_code == 204, removed.text
    profile = (await client.get(profile_url, headers=h)).json()
    assert (
        profile["employment_status"] == "inactive" and profile["account"]["state"] == "not_linked"
    )
    assert (
        await db_scalar("SELECT count(*) FROM gym_memberships WHERE id = :id", id=staff_row["id"])
        == 0
    )
