"""Milestone 4: QR check-in security, eligibility, concurrency, history, RBAC and RLS."""

from __future__ import annotations

import asyncio
import csv
import io
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from app.core.security import hash_opaque_token
from tests.integration.conftest import ApiFactory
from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    app_role_engine,
    assign,
    bearer,
    create_member,
    create_owner,
    create_plan,
    db_execute,
    db_scalar,
    error_code,
    register,
)

TZ = ZoneInfo("Asia/Kathmandu")
_phone = iter(range(9800100000, 9800200000))


def url(actor: Member, path: str) -> str:
    return f"{API}/gyms/{actor.gym_id}{path}"


def today() -> Any:
    return datetime.now(TZ).date()


async def new_member(
    client: AsyncClient,
    owner: Member,
    *,
    plan: dict[str, Any] | None = None,
    start_days_ago: int = 0,
    **fields: Any,
) -> dict[str, Any]:
    member = await create_member(client, owner, phone=str(next(_phone)), **fields)
    if plan is not None:
        start = today() - timedelta(days=start_days_ago)
        r = await assign(client, owner, member["id"], plan["id"], start_date=str(start))
        assert r.status_code == 201, r.text
    return member


async def member_login(client: AsyncClient, owner: Member, member: dict[str, Any]) -> Member:
    """Invite the member to the app and accept as a freshly registered user."""
    invited = await client.post(
        url(owner, f"/members/{member['id']}/app-access"), headers=bearer(owner.token)
    )
    assert invited.status_code == 201, invited.text
    token = parse_qs(urlparse(invited.json()["invite_url"]).query)["token"][0]
    auth = await register(client, email=member["email"], name=member["full_name"])
    accepted = await client.post(
        f"{API}/invitations/accept", json={"token": token}, headers=bearer(auth["access_token"])
    )
    assert accepted.status_code == 200, accepted.text
    membership = accepted.json()["membership"]
    assert membership["role"] == "member" and membership["member_id"] == member["id"]
    return Member(
        email=member["email"],
        user_id=auth["user"]["id"],
        token=auth["access_token"],
        refresh_token=None,
        gym_id=owner.gym_id,
        membership_id=membership["id"],
        role="member",
    )


async def qr(client: AsyncClient, me: Member) -> str:
    r = await client.post(url(me, "/me/attendance-qr"), headers=bearer(me.token))
    assert r.status_code == 200, r.text
    return str(r.json()["payload"])


async def scan(client: AsyncClient, staff: Member, payload: str) -> Any:
    return await client.post(
        url(staff, "/attendance/scan"), json={"payload": payload}, headers=bearer(staff.token)
    )


async def manual(
    client: AsyncClient, staff: Member, member_id: str, reason: str = "Phone at home"
) -> Any:
    return await client.post(
        url(staff, "/attendance/check-in"),
        json={"member_id": member_id, "reason": reason},
        headers=bearer(staff.token),
    )


@dataclass
class World:
    owner: Member
    desk: Member
    plan: dict[str, Any]
    member: dict[str, Any]
    me: Member


@pytest.fixture
async def world(client: AsyncClient) -> World:
    owner = await create_owner(client, "att")
    desk = await add_staff(client, owner, role="receptionist")
    plan = await create_plan(client, owner, name="Monthly", price="1500.00")
    member = await new_member(
        client, owner, plan=plan, full_name="Asha Gurung", email="asha.att@example.com"
    )
    me = await member_login(client, owner, member)
    return World(owner, desk, plan, member, me)


# --- QR credentials ---------------------------------------------------------------------------


async def test_member_qr_check_in_and_single_use(client: AsyncClient, world: World) -> None:
    me_resp = await client.get(f"{API}/auth/me", headers=bearer(world.me.token))
    gym = me_resp.json()["memberships"][0]
    assert sorted(gym["permissions"]) == ["ai:use", "gym:read", "self:attendance", "self:workouts"]

    issued = (
        await client.post(url(world.me, "/me/attendance-qr"), headers=bearer(world.me.token))
    ).json()
    payload = issued["payload"]
    assert payload.startswith("gnx1.") and len(payload) < 80
    assert issued["ttl_seconds"] == 45
    # The QR carries no personal or permanent identifiers.
    for secret in (
        world.member["id"],
        world.member["member_code"],
        world.member["email"],
        world.me.user_id,
        world.owner.gym_id,
    ):
        assert secret not in payload
    # Only the digest is stored.
    token = payload.removeprefix("gnx1.")
    assert (
        await db_scalar(
            "SELECT count(*) FROM attendance_qr_credentials WHERE token_hash = :h",
            h=hash_opaque_token(token),
        )
        == 1
    )
    assert (
        await db_scalar(
            "SELECT count(*) FROM attendance_qr_credentials WHERE token_hash = :t", t=token
        )
        == 0
    )

    ok = await scan(client, world.desk, payload)
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert body["record"]["status"] == "checked_in" and body["record"]["method"] == "qr"
    assert body["member"]["member_code"] == world.member["member_code"]
    assert (
        body["member"]["membership_status"] == "active" and body["member"]["plan_name"] == "Monthly"
    )
    assert "email" not in body["member"] and "phone" not in body["member"]

    replay = await scan(client, world.desk, payload)
    assert (replay.status_code, error_code(replay)) == (410, "qr_already_used")
    assert await db_scalar("SELECT count(*) FROM attendance_records") == 1
    outcomes = await db_scalar(
        "SELECT string_agg(outcome, ',' ORDER BY occurred_at) FROM attendance_scan_attempts"
    )
    assert outcomes == "checked_in,qr_already_used"


async def test_concurrent_code_requests_leave_one_live_code(
    client: AsyncClient, world: World
) -> None:
    requests = (
        client.post(url(world.me, "/me/attendance-qr"), headers=bearer(world.me.token))
        for _ in range(5)
    )
    results = await asyncio.gather(*requests)
    assert all(r.status_code == 200 for r in results)
    live = await db_scalar(
        "SELECT count(*) FROM attendance_qr_credentials "
        "WHERE consumed_at IS NULL AND revoked_at IS NULL AND expires_at > now()"
    )
    assert live == 1


async def test_expired_invalid_and_superseded_codes(client: AsyncClient, world: World) -> None:
    first = await qr(client, world.me)
    second = await qr(client, world.me)  # issuing a new code revokes the previous one
    old = await scan(client, world.desk, first)
    assert (old.status_code, error_code(old)) == (410, "qr_expired")

    await db_execute(
        "UPDATE attendance_qr_credentials SET expires_at = now() - interval '1 second', "
        "created_at = now() - interval '1 minute' "
        "WHERE revoked_at IS NULL"
    )
    expired = await scan(client, world.desk, second)
    assert (expired.status_code, error_code(expired)) == (410, "qr_expired")

    for junk in (
        "hello",
        "gnx1.",
        "gnx1.not-a-real-token-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
        "gnx1.<script>",
        "x" * 150,
    ):
        r = await scan(client, world.desk, junk)
        assert (r.status_code, error_code(r)) == (422, "invalid_qr"), junk
    assert await db_scalar("SELECT count(*) FROM attendance_records") == 0


async def test_qr_from_another_gym_is_invalid(client: AsyncClient, world: World) -> None:
    other = await create_owner(client, "att-b")
    payload = await qr(client, world.me)
    foreign = await scan(client, other, payload)
    assert (foreign.status_code, error_code(foreign)) == (422, "invalid_qr")
    # Not consumed: the member's own gym can still use it.
    assert (await scan(client, world.desk, payload)).status_code == 201


async def test_staff_cannot_issue_member_qr_and_member_cannot_use_staff_api(
    client: AsyncClient, world: World
) -> None:
    owner_qr = await client.post(
        url(world.owner, "/me/attendance-qr"), headers=bearer(world.owner.token)
    )
    assert (owner_qr.status_code, error_code(owner_qr)) == (403, "not_a_member_account")
    for method, path in (
        ("GET", "/attendance"),
        ("GET", "/members"),
        ("POST", "/attendance/scan"),
        ("GET", "/attendance/current"),
    ):
        r = await client.request(
            method,
            url(world.me, path),
            headers=bearer(world.me.token),
            json={"payload": "x"} if method == "POST" else None,
        )
        assert r.status_code == 403, (path, r.text)


async def test_qr_issue_and_scan_are_rate_limited(make_api: ApiFactory) -> None:
    _, client = await make_api(
        rate_limit_enabled=True, rate_limit_qr_issue="2/minute", rate_limit_qr_scan="3/minute"
    )
    owner = await create_owner(client, "rl")
    plan = await create_plan(client, owner)
    member = await new_member(client, owner, plan=plan, email="rl.member@example.com")
    me = await member_login(client, owner, member)
    assert (
        await client.post(url(me, "/me/attendance-qr"), headers=bearer(me.token))
    ).status_code == 200
    assert (
        await client.post(url(me, "/me/attendance-qr"), headers=bearer(me.token))
    ).status_code == 200
    third = await client.post(url(me, "/me/attendance-qr"), headers=bearer(me.token))
    assert (third.status_code, error_code(third)) == (429, "rate_limited")
    codes = [(await scan(client, owner, f"gnx1.guess{i}")).status_code for i in range(4)]
    assert codes == [422, 422, 422, 429]  # brute-force attempts are throttled


# --- Eligibility --------------------------------------------------------------------------------


async def test_eligibility_rules(client: AsyncClient) -> None:
    owner = await create_owner(client, "elig")
    monthly = await create_plan(client, owner, name="Monthly", grace_period_days=0)
    graceful = await create_plan(
        client, owner, name="Graceful", duration_value=7, duration_unit="days", grace_period_days=5
    )
    weekly = await create_plan(client, owner, name="Weekly", duration_value=7, duration_unit="days")

    active = await new_member(client, owner, plan=monthly)
    in_grace = await new_member(client, owner, plan=graceful, start_days_ago=9)  # ended 2 days ago
    expired = await new_member(client, owner, plan=weekly, start_days_ago=30)
    upcoming = await new_member(client, owner, plan=monthly, start_days_ago=-3)
    no_plan = await new_member(client, owner)
    cancelled = await new_member(client, owner, plan=monthly)
    sub = (
        await client.get(
            url(owner, f"/members/{cancelled['id']}/subscriptions"), headers=bearer(owner.token)
        )
    ).json()[0]
    await client.post(
        url(owner, f"/subscriptions/{sub['id']}/cancel"),
        json={"reason": "Moved away"},
        headers=bearer(owner.token),
    )
    suspended = await new_member(client, owner, plan=monthly)
    await client.post(
        url(owner, f"/members/{suspended['id']}/status"),
        json={"status": "suspended", "reason": "Unpaid"},
        headers=bearer(owner.token),
    )

    expected = {
        active["id"]: (201, None),
        in_grace["id"]: (201, None),
        expired["id"]: (409, "membership_expired"),
        upcoming["id"]: (409, "membership_not_started"),
        no_plan["id"]: (409, "no_membership"),
        cancelled["id"]: (409, "membership_cancelled"),
        suspended["id"]: (409, "member_suspended"),
    }
    for member_id, (status_code, code) in expected.items():
        check = (
            await client.get(
                url(owner, f"/members/{member_id}/eligibility"), headers=bearer(owner.token)
            )
        ).json()
        assert check["allowed"] is (status_code == 201)
        r = await manual(client, owner, member_id)
        assert r.status_code == status_code, (member_id, r.text)
        if code:
            assert error_code(r) == code
            # Staff see who it is (name/code) but no contact details.
            member_info = r.json()["error"]["details"][0]["member"]
            assert set(member_info) >= {"member_code", "full_name"} and "email" not in member_info
    grace_record = await db_scalar(
        "SELECT count(*) FROM attendance_records WHERE member_id = :m", m=in_grace["id"]
    )
    assert grace_record == 1

    # Staff alerts for refused suspended/expired members: one per member per day.
    await manual(client, owner, suspended["id"])
    denied = await db_scalar("SELECT count(*) FROM notifications WHERE kind = 'check_in_denied'")
    assert denied == 2


async def test_visit_limit_is_snapshotted_and_enforced(client: AsyncClient) -> None:
    owner = await create_owner(client, "visits")
    plan = await create_plan(client, owner, name="Ten-pack", max_visits=2)
    member = await new_member(client, owner, plan=plan)
    # Raising the plan's limit later does not change an existing subscription.
    await client.patch(
        url(owner, f"/plans/{plan['id']}"), json={"max_visits": 50}, headers=bearer(owner.token)
    )
    for _ in range(2):
        r = await manual(client, owner, member["id"])
        assert r.status_code == 201, r.text
        await client.post(
            url(owner, f"/attendance/{r.json()['record']['id']}/check-out"),
            headers=bearer(owner.token),
        )
    assert r.json()["member"]["visits_used"] == 2 and r.json()["member"]["visits_allowed"] == 2
    third = await manual(client, owner, member["id"])
    assert (third.status_code, error_code(third)) == (409, "visit_limit_reached")
    # A voided visit no longer counts.
    record_id = r.json()["record"]["id"]
    await client.post(
        url(owner, f"/attendance/{record_id}/void"),
        json={"reason": "Scanned by mistake"},
        headers=bearer(owner.token),
    )
    assert (await manual(client, owner, member["id"])).status_code == 201


# --- Check-in / check-out -----------------------------------------------------------------------


async def test_duplicate_check_in_and_check_out(client: AsyncClient, world: World) -> None:
    first = await scan(client, world.desk, await qr(client, world.me))
    record_id = first.json()["record"]["id"]
    again = await scan(client, world.desk, await qr(client, world.me))
    assert (again.status_code, error_code(again)) == (409, "already_checked_in")
    assert again.json()["error"]["details"][0]["member"]["open_record_id"] == record_id
    current = (
        await client.get(url(world.desk, "/attendance/current"), headers=bearer(world.desk.token))
    ).json()
    assert [c["id"] for c in current] == [record_id]

    await db_execute(
        "UPDATE attendance_records SET check_in_at = now() - interval '75 minutes' WHERE id = :id",
        id=record_id,
    )
    out = await client.post(
        url(world.desk, f"/attendance/{record_id}/check-out"),
        json={},
        headers=bearer(world.desk.token),
    )
    assert out.status_code == 200, out.text
    assert (
        out.json()["status"] == "checked_out"
        and 74 * 60 <= out.json()["duration_seconds"] <= 76 * 60
    )
    twice = await client.post(
        url(world.desk, f"/attendance/{record_id}/check-out"), headers=bearer(world.desk.token)
    )
    assert (twice.status_code, error_code(twice)) == (409, "not_checked_in")
    none_open = await client.post(
        url(world.desk, "/attendance/check-out"),
        json={"member_id": world.member["id"]},
        headers=bearer(world.desk.token),
    )
    assert (none_open.status_code, error_code(none_open)) == (409, "not_checked_in")
    # Checked out -> may check in again.
    assert (await scan(client, world.desk, await qr(client, world.me))).status_code == 201
    by_member = await client.post(
        url(world.desk, "/attendance/check-out"),
        json={"member_id": world.member["id"], "note": "Left early"},
        headers=bearer(world.desk.token),
    )
    assert by_member.status_code == 200
    events = await db_scalar(
        "SELECT string_agg(action, ',' ORDER BY occurred_at) FROM attendance_events"
    )
    assert events == "check_in,check_out,check_in,check_out"


async def test_concurrent_scans_and_check_ins_create_one_visit(
    client: AsyncClient, world: World
) -> None:
    payload = await qr(client, world.me)
    results = await asyncio.gather(*(scan(client, world.desk, payload) for _ in range(6)))
    codes = sorted(r.status_code for r in results)
    assert codes == [201, 410, 410, 410, 410, 410], [r.text for r in results]
    assert await db_scalar("SELECT count(*) FROM attendance_records") == 1

    await client.post(
        url(world.desk, "/attendance/check-out"),
        json={"member_id": world.member["id"]},
        headers=bearer(world.desk.token),
    )
    results = await asyncio.gather(
        *(manual(client, world.desk, world.member["id"]) for _ in range(6))
    )
    assert sorted(r.status_code for r in results) == [201, 409, 409, 409, 409, 409]
    assert (
        await db_scalar("SELECT count(*) FROM attendance_records WHERE status = 'checked_in'") == 1
    )


async def test_stale_visit_is_auto_closed(
    client: AsyncClient, world: World, make_api: ApiFactory
) -> None:
    from app.jobs import attendance_maintenance

    first = await manual(client, world.desk, world.member["id"])
    old_id = first.json()["record"]["id"]
    await db_execute(
        "UPDATE attendance_records SET check_in_at = now() - interval '13 hours' WHERE id = :id",
        id=old_id,
    )
    fresh = await scan(client, world.desk, await qr(client, world.me))
    assert fresh.status_code == 201, fresh.text
    old = await db_scalar(
        "SELECT status || ':' || check_out_method || ':' || coalesce(check_out_at::text, "
        "'no-time') FROM attendance_records "
        "WHERE id = :id",
        id=old_id,
    )
    assert old == "auto_closed:auto:no-time"

    # The hourly job does the same for visits nobody touches, and purges unused codes.
    await db_execute(
        "UPDATE attendance_records SET check_in_at = now() - interval '20 hours' WHERE id = :id",
        id=fresh.json()["record"]["id"],
    )
    await qr(client, world.me)
    await db_execute(
        "UPDATE attendance_qr_credentials SET created_at = now() - interval '3 hours', "
        "expires_at = now() - interval '2 hours' "
        "WHERE consumed_at IS NULL"
    )
    app, _ = await make_api()
    result = await attendance_maintenance(app.state.settings, engine=app.state.engine)
    assert result[world.owner.gym_id] == {"auto_closed": 1, "credentials_purged": 1}
    assert (
        await db_scalar("SELECT count(*) FROM attendance_records WHERE status = 'checked_in'") == 0
    )
    assert (
        await db_scalar(
            "SELECT count(*) FROM attendance_qr_credentials WHERE consumed_at IS NOT NULL"
        )
        == 1
    )


# --- Corrections, voids, history ----------------------------------------------------------------


async def test_corrections_and_voids_are_audited(client: AsyncClient, world: World) -> None:
    rec = (await manual(client, world.desk, world.member["id"])).json()["record"]
    rid = rec["id"]
    patch_url = url(world.owner, f"/attendance/{rid}")
    no_reason = await client.patch(
        patch_url,
        json={"check_out_at": datetime.now(TZ).isoformat()},
        headers=bearer(world.owner.token),
    )
    assert no_reason.status_code == 422
    desk_try = await client.patch(
        patch_url,
        json={"check_out_at": datetime.now(TZ).isoformat(), "reason": "Forgot"},
        headers=bearer(world.desk.token),
    )
    assert desk_try.status_code == 403
    check_in = datetime.fromisoformat(rec["check_in_at"])
    future = await client.patch(
        patch_url,
        json={
            "check_out_at": (datetime.now(TZ) + timedelta(hours=2)).isoformat(),
            "reason": "Typo fix",
        },
        headers=bearer(world.owner.token),
    )
    assert (future.status_code, error_code(future)) == (422, "time_in_future")
    before = await client.patch(
        patch_url,
        json={"check_out_at": (check_in - timedelta(minutes=5)).isoformat(), "reason": "Typo fix"},
        headers=bearer(world.owner.token),
    )
    assert (before.status_code, error_code(before)) == (422, "check_out_before_in")

    new_in = check_in - timedelta(minutes=90)
    fixed = await client.patch(
        patch_url,
        json={
            "check_in_at": new_in.isoformat(),
            "check_out_at": (new_in + timedelta(minutes=60)).isoformat(),
            "reason": "Member forgot to scan out",
        },
        headers=bearer(world.owner.token),
    )
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["status"] == "checked_out" and fixed.json()["duration_seconds"] == 3600
    assert fixed.json()["correction_reason"] == "Member forgot to scan out"

    voided = await client.post(
        url(world.owner, f"/attendance/{rid}/void"),
        json={"reason": "Duplicate entry"},
        headers=bearer(world.owner.token),
    )
    assert voided.status_code == 200 and voided.json()["status"] == "voided"
    again = await client.post(
        url(world.owner, f"/attendance/{rid}/void"),
        json={"reason": "Duplicate entry"},
        headers=bearer(world.owner.token),
    )
    assert (again.status_code, error_code(again)) == (409, "attendance_voided")
    fix_void = await client.patch(
        patch_url,
        json={"check_in_at": new_in.isoformat(), "reason": "Another fix"},
        headers=bearer(world.owner.token),
    )
    assert (fix_void.status_code, error_code(fix_void)) == (409, "attendance_voided")

    detail = (await client.get(patch_url, headers=bearer(world.owner.token))).json()
    assert [e["action"] for e in detail["events"]] == ["check_in", "correct", "void"]
    assert (
        detail["events"][1]["previous"]["status"] == "checked_in"
        and detail["events"][1]["reason"] == "Member forgot to scan out"
    )
    actions = await db_scalar(
        "SELECT string_agg(action, ',' ORDER BY occurred_at) FROM audit_logs "
        "WHERE action LIKE 'attendance.%'"
    )
    assert actions == "attendance.manual_check_in,attendance.corrected,attendance.voided"
    # Voided visits disappear from history and counts but are kept.
    listed = (
        await client.get(url(world.owner, "/attendance"), headers=bearer(world.owner.token))
    ).json()
    assert listed["total"] == 0
    with_voided = (
        await client.get(
            url(world.owner, "/attendance"),
            params={"include_voided": True},
            headers=bearer(world.owner.token),
        )
    ).json()
    assert with_voided["total"] == 1


async def test_history_filters_and_csv(client: AsyncClient) -> None:
    owner = await create_owner(client, "hist")
    plan = await create_plan(client, owner)
    a = await new_member(client, owner, plan=plan, full_name="=HYPERLINK(1)")
    b = await new_member(client, owner, plan=plan, full_name="Bikash Rai")
    ra = (await manual(client, owner, a["id"], reason="@SUM(A1)")).json()["record"]["id"]
    rb = (await manual(client, owner, b["id"])).json()["record"]["id"]
    await db_execute(
        "UPDATE attendance_records SET check_in_at = now() - interval '3 days' WHERE id = :id",
        id=rb,
    )

    def get(**params: Any) -> Any:
        return client.get(url(owner, "/attendance"), params=params, headers=bearer(owner.token))

    assert (await get()).json()["total"] == 2
    assert [i["id"] for i in (await get(q="bikash")).json()["items"]] == [rb]
    assert [i["id"] for i in (await get(q=b["member_code"])).json()["items"]] == [rb]
    assert [i["id"] for i in (await get(date_from=str(today()))).json()["items"]] == [ra]
    assert [
        i["id"] for i in (await get(status="checked_in", sort="check_in_at")).json()["items"]
    ] == [rb, ra]
    page = (await get(limit=1, offset=1)).json()
    assert (page["total"], len(page["items"])) == (2, 1)
    assert (await get(q="100%_")).json()["total"] == 0  # LIKE wildcards are escaped
    bad = await get(date_from="2026-12-31", date_to="2026-01-01")
    assert bad.status_code == 422

    exported = await client.get(
        url(owner, "/attendance/export.csv"),
        params={"date_from": str(today())},
        headers=bearer(owner.token),
    )
    assert exported.status_code == 200 and exported.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(exported.text.lstrip("﻿"))))
    assert len(rows) == 2  # header + today's visit only (filters applied)
    assert rows[1][1] == "'=HYPERLINK(1)" and rows[1][7] == "'@SUM(A1)"


# --- Analytics & member profile -----------------------------------------------------------------


async def test_analytics_and_member_summary(client: AsyncClient) -> None:
    owner = await create_owner(client, "ana")
    plan = await create_plan(client, owner, duration_value=3, duration_unit="months")
    regular = await new_member(client, owner, plan=plan, start_days_ago=40)
    once = await new_member(client, owner, plan=plan, start_days_ago=40)
    idle = await new_member(client, owner, plan=plan, start_days_ago=40)

    async def visit(member: dict[str, Any], days_ago: int, hour: int) -> None:
        r = await manual(client, owner, member["id"])
        rid = r.json()["record"]["id"]
        local = datetime.combine(
            today() - timedelta(days=days_ago), datetime.min.time(), TZ
        ).replace(hour=hour)
        await db_execute(
            "UPDATE attendance_records SET check_in_at = :t, check_out_at = :o, "
            "duration_seconds = 3600, status = 'checked_out' "
            "WHERE id = :id",
            t=local,
            o=local + timedelta(hours=1),
            id=rid,
        )

    for days_ago in (1, 2, 3):
        await visit(regular, days_ago, 7)
    await visit(once, 1, 18)
    # "regular" was far more active 30-60 days ago -> declining.
    for days_ago in range(33, 47, 2):  # 7 visits 30-60 days ago vs 3 recently
        await visit(regular, days_ago, 7)

    data = (
        await client.get(url(owner, "/attendance/analytics"), headers=bearer(owner.token))
    ).json()
    assert (data["total_visits"], data["unique_visitors"], data["repeat_visitors"]) == (4, 2, 1)
    assert data["average_visits_per_member"] == 2.0 and data["average_duration_minutes"] == 60.0
    assert len(data["daily"]) == 30 and sum(p["visits"] for p in data["daily"]) == 4
    assert (
        sum(p["visits"] for p in data["weekly"]) == 4
        and sum(p["visits"] for p in data["monthly"]) == 4
    )
    peaks = {p["hour"]: p["visits"] for p in data["peak_hours"]}
    assert (peaks[7], peaks[18]) == (3, 1)
    assert sum(d["visits"] for d in data["weekdays"]) == 4
    assert [m["member_id"] for m in data["declining_members"]] == [regular["id"]]
    assert data["declining_members"][0]["previous_visits"] == 7
    assert [m["member_id"] for m in data["inactive_members"]] == [idle["id"]]

    summary = (
        await client.get(
            url(owner, f"/members/{regular['id']}/attendance/summary"), headers=bearer(owner.token)
        )
    ).json()
    assert (summary["total_visits"], summary["visits_last_30_days"]) == (10, 3)
    assert len(summary["weekly"]) == 12 and summary["average_duration_minutes"] == 60.0

    overview = (
        await client.get(url(owner, "/attendance/today"), headers=bearer(owner.token))
    ).json()
    assert overview["visits"] == 0 and overview["currently_checked_in"] == 0


async def test_member_self_service(client: AsyncClient, world: World) -> None:
    elig = (
        await client.get(url(world.me, "/me/eligibility"), headers=bearer(world.me.token))
    ).json()
    assert elig["allowed"] is True and elig["plan_name"] == "Monthly"
    await scan(client, world.desk, await qr(client, world.me))
    mine = (
        await client.get(url(world.me, "/me/attendance"), headers=bearer(world.me.token))
    ).json()
    assert mine["total"] == 1
    # Members never see which staff account acted or staff-written reasons.
    own = mine["items"][0]
    assert own["checked_in_by_user_id"] is None and own["note"] is None
    assert own["subscription_id"] is None and own["check_in_at"]
    summary = (
        await client.get(url(world.me, "/me/attendance/summary"), headers=bearer(world.me.token))
    ).json()
    assert summary["total_visits"] == 1
    # Suspension is reflected for the member too.
    await client.post(
        url(world.owner, f"/members/{world.member['id']}/status"),
        json={"status": "suspended"},
        headers=bearer(world.owner.token),
    )
    elig = (
        await client.get(url(world.me, "/me/eligibility"), headers=bearer(world.me.token))
    ).json()
    assert (elig["allowed"], elig["code"]) == (False, "member_suspended")


async def test_member_app_access_management(client: AsyncClient, world: World) -> None:
    status_url = url(world.owner, f"/members/{world.member['id']}/app-access")
    st = (await client.get(status_url, headers=bearer(world.owner.token))).json()
    assert st["has_login"] is True and st["login_email"] == world.member["email"]
    dup = await client.post(status_url, headers=bearer(world.owner.token))
    assert (dup.status_code, error_code(dup)) == (409, "member_already_linked")
    no_email = await new_member(client, world.owner, plan=world.plan)
    r = await client.post(
        url(world.owner, f"/members/{no_email['id']}/app-access"), headers=bearer(world.owner.token)
    )
    assert (r.status_code, error_code(r)) == (422, "member_email_required")
    # Member invitations never show up as staff invitations.
    staff_list = (
        await client.get(url(world.owner, "/invitations"), headers=bearer(world.owner.token))
    ).json()
    assert all(i["role"] != "member" for i in staff_list["items"])

    revoked = await client.delete(status_url, headers=bearer(world.owner.token))
    assert revoked.status_code == 204
    gone = await client.post(url(world.me, "/me/attendance-qr"), headers=bearer(world.me.token))
    assert gone.status_code == 404  # no longer a member of this gym
    assert await db_scalar("SELECT count(*) FROM audit_logs WHERE action LIKE 'member_app.%'") == 3


async def test_wrong_account_cannot_accept_member_invitation(client: AsyncClient) -> None:
    owner = await create_owner(client, "inv")
    plan = await create_plan(client, owner)
    member = await new_member(client, owner, plan=plan, email="right.person@example.com")
    invited = await client.post(
        url(owner, f"/members/{member['id']}/app-access"), headers=bearer(owner.token)
    )
    token = parse_qs(urlparse(invited.json()["invite_url"]).query)["token"][0]
    intruder = await register(client, email="someone.else@example.com")
    r = await client.post(
        f"{API}/invitations/accept", json={"token": token}, headers=bearer(intruder["access_token"])
    )
    assert (r.status_code, error_code(r)) == (403, "invitation_email_mismatch")


# --- RBAC, tenant isolation, RLS ----------------------------------------------------------------


async def test_attendance_rbac_matrix(client: AsyncClient, world: World) -> None:
    trainer = await add_staff(client, world.owner, role="trainer")
    manager = await add_staff(client, world.owner, role="manager")
    rid = (await manual(client, world.owner, world.member["id"])).json()["record"]["id"]
    second = await new_member(client, world.owner, plan=world.plan)
    third = await new_member(client, world.owner, plan=world.plan)
    reason = {"reason": "Phone at home"}
    checks: list[tuple[str, str, dict[str, Any] | None, dict[str, int]]] = [
        ("GET", "/attendance", None, {"trainer": 200, "desk": 200, "manager": 200}),
        ("GET", "/attendance/current", None, {"trainer": 200, "desk": 200}),
        ("GET", "/attendance/today", None, {"trainer": 200, "desk": 200}),
        ("GET", f"/attendance/{rid}", None, {"trainer": 200}),
        ("POST", "/attendance/scan", {"payload": "gnx1.abc"}, {"trainer": 403, "desk": 422}),
        (
            "POST",
            "/attendance/check-in",
            {"member_id": second["id"], **reason},
            {"trainer": 403, "desk": 201},
        ),
        ("POST", "/attendance/check-in", {"member_id": third["id"], **reason}, {"manager": 201}),
        ("GET", f"/members/{world.member['id']}/eligibility", None, {"trainer": 403, "desk": 200}),
        (
            "PATCH",
            f"/attendance/{rid}",
            {"check_in_at": datetime.now(TZ).isoformat(), "reason": "x" * 5},
            {"trainer": 403, "desk": 403},
        ),
        (
            "POST",
            f"/attendance/{rid}/void",
            {"reason": "Wrong person"},
            {"trainer": 403, "desk": 403},
        ),
        ("GET", "/attendance/export.csv", None, {"trainer": 403, "desk": 403, "manager": 200}),
        ("GET", "/attendance/analytics", None, {"trainer": 403, "desk": 403, "manager": 200}),
        ("POST", f"/members/{world.member['id']}/app-access", None, {"trainer": 403}),
        ("POST", f"/attendance/{rid}/check-out", {}, {"trainer": 403, "desk": 200}),
    ]
    actors = {"trainer": trainer, "desk": world.desk, "manager": manager}
    failures = []
    for method, path, body, expected in checks:
        for role, code in expected.items():
            r = await client.request(
                method, url(actors[role], path), json=body, headers=bearer(actors[role].token)
            )
            if r.status_code != code:
                failures.append((role, method, path, r.status_code, code, r.text[:120]))
    assert not failures, failures


async def test_cross_tenant_attendance_is_isolated(client: AsyncClient, world: World) -> None:
    other = await create_owner(client, "att-x")
    rid = (await manual(client, world.owner, world.member["id"])).json()["record"]["id"]
    for method, path, body in (
        ("GET", f"/attendance/{rid}", None),
        ("POST", f"/attendance/{rid}/check-out", {}),
        ("POST", f"/attendance/{rid}/void", {"reason": "Not ours"}),
        ("GET", f"/members/{world.member['id']}/attendance/summary", None),
        ("POST", "/attendance/check-in", {"member_id": world.member["id"], "reason": "Sneaky"}),
    ):
        r = await client.request(
            method, f"{API}/gyms/{other.gym_id}{path}", json=body, headers=bearer(other.token)
        )
        assert r.status_code == 404, (path, r.text)
    # Using gym A's id in the URL is refused for B's owner.
    assert (
        await client.get(url(world.owner, "/attendance"), headers=bearer(other.token))
    ).status_code == 404
    assert (
        await client.get(f"{API}/gyms/{other.gym_id}/attendance", headers=bearer(other.token))
    ).json()["total"] == 0
    assert (
        await db_scalar("SELECT status FROM attendance_records WHERE id = :id", id=rid)
        == "checked_in"
    )


async def test_rls_on_attendance_tables(client: AsyncClient, world: World) -> None:
    other = await create_owner(client, "att-r")
    plan_b = await create_plan(client, other)
    member_b = await new_member(client, other, plan=plan_b)
    await manual(client, other, member_b["id"])
    await scan(client, world.desk, await qr(client, world.me))
    tables = (
        "attendance_records",
        "attendance_events",
        "attendance_scan_attempts",
        "attendance_qr_credentials",
    )
    engine = app_role_engine()
    try:
        async with engine.connect() as conn:
            async with conn.begin():
                for table in tables:
                    assert await conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table
            async with conn.begin():
                await conn.execute(
                    text("SELECT set_config('app.current_gym_id', :g, true)"),
                    {"g": world.owner.gym_id},
                )
                for table in ("attendance_records", "attendance_events"):
                    gyms = set(
                        (
                            await conn.execute(text(f"SELECT DISTINCT gym_id::text FROM {table}"))
                        ).scalars()
                    )
                    assert gyms == {world.owner.gym_id}, table
                for table in (
                    "attendance_records",
                    "attendance_events",
                    "attendance_scan_attempts",
                ):
                    assert (await conn.execute(text(f"DELETE FROM {table}"))).rowcount == 0, table
                # Consumed credentials back attendance history and cannot be deleted either.
                assert (
                    await conn.execute(text("DELETE FROM attendance_qr_credentials"))
                ).rowcount == 0
                hijack = await conn.execute(
                    text("UPDATE attendance_records SET status = 'voided' WHERE gym_id = :b"),
                    {"b": other.gym_id},
                )
                assert hijack.rowcount == 0
                events = await conn.execute(text("UPDATE attendance_events SET reason = 'x'"))
                assert events.rowcount == 0  # history is append-only
    finally:
        await engine.dispose()
    assert await db_scalar("SELECT count(*) FROM attendance_records") == 2


async def test_inactive_member_reminder_is_staff_only(make_api: ApiFactory) -> None:
    from tests.integration.helpers import RecordingEmailSender, enable_methods

    app, client = await make_api()
    sender = RecordingEmailSender()
    app.state.email_sender = sender
    owner = await create_owner(client, "idle")
    await enable_methods(client, owner, ["cash"], email_reminders_enabled=True)
    plan = await create_plan(client, owner, duration_value=3, duration_unit="months")
    idle = await new_member(client, owner, plan=plan, start_days_ago=20, email="idle@example.com")
    await client.put(
        url(owner, f"/members/{idle['id']}/notification-preferences"),
        json={"email_reminders": True},
        headers=bearer(owner.token),
    )
    await client.post(url(owner, "/reminders/run"), headers=bearer(owner.token))
    await client.post(url(owner, "/reminders/run"), headers=bearer(owner.token))
    rows = await db_scalar(
        "SELECT string_agg(channel, ',') FROM notifications WHERE kind = 'member_inactive'"
    )
    assert rows == "in_app"  # once (weekly dedupe), never emailed
    assert all("visited" not in m.subject for m in sender.sent)
