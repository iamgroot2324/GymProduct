"""Personal-training sessions (Milestone 5, stage 7): booking rules, availability and time off,
gym time zones and daylight saving, overlaps and concurrency, manager overrides, lifecycle,
member self-service, RBAC and tenant isolation. The gym uses America/New_York (DST)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from httpx import AsyncClient, Response

from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    bearer,
    create_owner,
    db_execute,
    db_scalar,
    error_code,
)
from tests.integration.helpers import assign as assign_membership
from tests.integration.helpers import create_plan as create_membership_plan
from tests.integration.test_attendance import member_login
from tests.integration.test_trainers import trainer_login
from tests.integration.test_workout_assignments import as_member, link, member

NY = ZoneInfo("America/New_York")
HOURS = [
    {"weekday": 1, "start_time": "09:00", "end_time": "12:00"},
    {"weekday": 3, "start_time": "14:00", "end_time": "16:00"},
    {"weekday": 7, "start_time": "01:00", "end_time": "04:00"},
]


def url(actor: Member, path: str) -> str:
    return f"{API}/gyms/{actor.gym_id}{path}"


def next_monday() -> date:
    today = datetime.now(NY).date()
    return today + timedelta(days=7 - today.weekday() + 7)  # Monday of the week after next


def at(day: date, hhmm: str) -> str:
    hour, minute = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=NY).isoformat()


@dataclass
class World:
    owner: Member
    trainer: dict[str, Any]
    trainer_token: str
    plan: dict[str, Any]


async def world(client: AsyncClient, label: str = "alpha") -> World:
    owner = await create_owner(client, label)
    await db_execute("UPDATE gyms SET timezone = 'America/New_York' WHERE id = :g", g=owner.gym_id)
    trainer, token = await trainer_login(client, owner)
    resp = await client.put(
        url(owner, f"/trainers/{trainer['id']}/availability"),
        json={"slots": HOURS},
        headers=bearer(owner.token),
    )
    assert resp.status_code == 200, resp.text
    plan = await create_membership_plan(client, owner, name="Monthly")
    return World(owner, trainer, token, plan)


async def paying_member(client: AsyncClient, w: World, name: str = "Asha") -> dict[str, Any]:
    m = await member(client, w.owner, name)
    sub = await assign_membership(client, w.owner, m["id"], w.plan["id"])
    assert sub.status_code == 201, sub.text
    return m


async def book(client: AsyncClient, actor: Member, **body: Any) -> Response:
    body.setdefault("duration_minutes", 60)
    return await client.post(
        url(actor, "/training-sessions"), json=body, headers=bearer(actor.token)
    )


async def act(
    client: AsyncClient, actor: Member, sid: str, action: str, body: Any = None
) -> Response:
    return await client.post(
        url(actor, f"/training-sessions/{sid}/{action}"),
        json=body or {},
        headers=bearer(actor.token),
    )


async def test_staff_booking_and_validation(client: AsyncClient) -> None:
    w = await world(client)
    rival = await create_owner(client, "bravo")
    m = await paying_member(client, w)
    monday = next_monday()
    ok = await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=m["id"],
        starts_at=at(monday, "09:00"),
        notes="Assessment",
    )
    assert ok.status_code == 201, ok.text
    s = ok.json()
    expected = datetime(monday.year, monday.month, monday.day, 9, tzinfo=NY).astimezone(UTC)
    assert datetime.fromisoformat(s["starts_at"]) == expected and s["duration_minutes"] == 60
    assert (s["status"], s["booking_state"], s["outside_availability"]) == (
        "scheduled",
        "confirmed",
        False,
    )
    assert [e["action"] for e in s["history"]] == ["booked"] and s["timezone"] == "America/New_York"

    m2 = await paying_member(client, w, "Bina")
    cases: list[tuple[dict[str, Any], int, str | None]] = [
        ({"starts_at": at(monday, "08:30")}, 409, "trainer_unavailable"),
        ({"starts_at": at(monday, "11:30")}, 409, "trainer_unavailable"),  # runs past 12:00
        ({"starts_at": at(monday + timedelta(days=1), "10:00")}, 409, "trainer_unavailable"),
        ({"starts_at": "2020-01-06T09:00:00-05:00"}, 422, "session_in_past"),
        ({"starts_at": f"{monday}T10:00:00"}, 422, None),  # no offset
        ({"starts_at": at(monday, "10:00"), "duration_minutes": 10}, 422, None),
        ({"starts_at": at(monday, "10:00"), "duration_minutes": 241}, 422, None),
        ({"starts_at": at(monday, "10:00"), "duration_minutes": 17}, 422, None),
    ]
    for body, status_code, code in cases:
        resp = await book(client, w.owner, trainer_id=w.trainer["id"], member_id=m2["id"], **body)
        assert resp.status_code == status_code, (body, resp.text)
        if code:
            assert error_code(resp) == code

    no_plan = await member(client, w.owner, "Chandra")
    refused = await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=no_plan["id"],
        starts_at=at(monday, "10:00"),
    )
    assert refused.status_code == 409 and error_code(refused) == "membership_required"
    # Time off is respected.
    await client.post(
        url(w.owner, f"/trainers/{w.trainer['id']}/time-off"),
        json={"starts_at": at(monday, "10:30"), "ends_at": at(monday, "11:00")},
        headers=bearer(w.owner.token),
    )
    away = await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=m2["id"],
        starts_at=at(monday, "10:00"),
    )
    assert away.status_code == 409 and away.json()["error"]["details"][0]["message"] == "time_off"
    # Other gyms' trainers/members do not resolve; suspended trainers take no bookings.
    rival_member = await member(client, rival, "Rival")
    assert (
        await book(
            client,
            w.owner,
            trainer_id=w.trainer["id"],
            member_id=rival_member["id"],
            starts_at=at(monday, "11:00"),
        )
    ).status_code == 404
    await client.post(
        url(w.owner, f"/trainers/{w.trainer['id']}/status"),
        json={"status": "suspended", "reason": "Review"},
        headers=bearer(w.owner.token),
    )
    suspended = await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=m2["id"],
        starts_at=at(monday, "11:00"),
    )
    assert suspended.status_code == 409 and error_code(suspended) == "trainer_not_active"


async def test_overlaps_back_to_back_and_concurrency(client: AsyncClient) -> None:
    w = await world(client)
    other, _ = await trainer_login(client, w.owner)
    await client.put(
        url(w.owner, f"/trainers/{other['id']}/availability"),
        json={"slots": HOURS},
        headers=bearer(w.owner.token),
    )
    asha, bina = await paying_member(client, w, "Asha"), await paying_member(client, w, "Bina")
    monday = next_monday()
    first = (
        await book(
            client,
            w.owner,
            trainer_id=w.trainer["id"],
            member_id=asha["id"],
            starts_at=at(monday, "09:00"),
        )
    ).json()
    busy = await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=bina["id"],
        starts_at=at(monday, "09:30"),
    )
    assert busy.status_code == 409 and error_code(busy) == "trainer_busy"
    member_busy = await book(
        client, w.owner, trainer_id=other["id"], member_id=asha["id"], starts_at=at(monday, "09:30")
    )
    assert member_busy.status_code == 409 and error_code(member_busy) == "member_busy"
    back_to_back = await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=bina["id"],
        starts_at=at(monday, "10:00"),
    )
    assert back_to_back.status_code == 201
    await act(client, w.owner, first["id"], "cancel", {"reason": "Member unwell"})
    rebooked = await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=bina["id"],
        starts_at=at(monday, "09:00"),
    )
    assert rebooked.status_code == 201

    members = [await paying_member(client, w, f"Racer{i}") for i in range(3)]
    results = await asyncio.gather(
        *(
            book(
                client,
                w.owner,
                trainer_id=w.trainer["id"],
                member_id=mm["id"],
                starts_at=at(monday, "11:00"),
            )
            for mm in members
        )
    )
    assert sorted(r.status_code for r in results) == [201, 409, 409]
    assert (
        await db_scalar(
            "SELECT count(*) FROM training_sessions "
            "WHERE trainer_id = :t AND status <> 'cancelled' "
            "AND starts_at = :s",
            t=w.trainer["id"],
            s=datetime.fromisoformat(at(monday, "11:00")),
        )
        == 1
    )


async def test_manager_override_rules_and_audit(client: AsyncClient) -> None:
    w = await world(client)
    manager = await add_staff(client, w.owner, role="manager")
    desk = await add_staff(client, w.owner, role="receptionist")
    t = as_member(w.trainer_token, w.owner.gym_id)
    m = await paying_member(client, w)
    await link(client, w.owner, w.trainer["id"], m["id"])
    monday = next_monday()
    late = {"trainer_id": w.trainer["id"], "member_id": m["id"], "starts_at": at(monday, "18:00")}
    assert (
        await book(client, desk, **late, override_reason="Evening slot agreed")
    ).status_code == 403
    assert (await book(client, t, **late, override_reason="Evening slot agreed")).status_code == 403
    assert (
        await book(client, manager, **late, override_reason="ok")
    ).status_code == 422  # reason too short
    overridden = await book(client, manager, **late, override_reason="Member works day shifts")
    assert overridden.status_code == 201, overridden.text
    assert overridden.json()["outside_availability"] is True
    assert overridden.json()["override_reason"] == "Member works day shifts"
    still_busy = await book(
        client,
        manager,
        trainer_id=w.trainer["id"],
        member_id=(await paying_member(client, w, "B"))["id"],
        starts_at=at(monday, "18:30"),
        override_reason="Trying to double book",
    )
    assert still_busy.status_code == 409 and error_code(still_busy) == "trainer_busy"
    inside = await book(
        client,
        manager,
        trainer_id=w.trainer["id"],
        member_id=m["id"],
        starts_at=at(monday, "09:00"),
        override_reason="Not actually needed",
    )
    assert (
        inside.json()["outside_availability"] is False and inside.json()["override_reason"] is None
    )
    audits = await db_scalar(
        "SELECT count(*) FROM audit_logs WHERE action = 'session.availability_overridden'"
    )
    assert audits == 1
    detail = await db_scalar(
        "SELECT details->>'reason' FROM audit_logs WHERE action = 'session.availability_overridden'"
    )
    assert detail == "Member works day shifts"
    # Rescheduling outside hours also needs (and records) an override.
    moved = await act(
        client,
        w.owner,
        inside.json()["id"],
        "reschedule",
        {"starts_at": at(monday, "07:00"), "duration_minutes": 60},
    )
    assert moved.status_code == 409 and error_code(moved) == "trainer_unavailable"
    moved = await act(
        client,
        w.owner,
        inside.json()["id"],
        "reschedule",
        {
            "starts_at": at(monday, "07:00"),
            "duration_minutes": 60,
            "override_reason": "Early start agreed",
        },
    )
    assert moved.status_code == 200 and moved.json()["outside_availability"] is True
    assert (
        await db_scalar(
            "SELECT count(*) FROM audit_logs WHERE action = 'session.availability_overridden'"
        )
        == 2
    )


async def test_lifecycle_member_booking_and_history(client: AsyncClient) -> None:
    w = await world(client)
    manager = await add_staff(client, w.owner, role="manager")
    t = as_member(w.trainer_token, w.owner.gym_id)
    m = await paying_member(client, w)
    me = await member_login(client, w.owner, m)
    monday = next_monday()
    trainers = (await client.get(url(me, "/me/bookable-trainers"), headers=bearer(me.token))).json()
    assert [x["id"] for x in trainers] == [w.trainer["id"]]

    mine = await client.post(
        url(me, "/me/training-sessions"),
        json={"trainer_id": w.trainer["id"], "starts_at": at(monday, "09:00")},
        headers=bearer(me.token),
    )
    assert mine.status_code == 201, mine.text
    sid = mine.json()["id"]
    assert (
        mine.json()["booking_state"] == "pending_confirmation" and mine.json()["can_change"] is True
    )
    outside = await client.post(
        url(me, "/me/training-sessions"),
        json={"trainer_id": w.trainer["id"], "starts_at": at(monday, "13:00")},
        headers=bearer(me.token),
    )
    assert outside.status_code == 409 and error_code(outside) == "trainer_unavailable"
    far = await client.post(
        url(me, "/me/training-sessions"),
        json={"trainer_id": w.trainer["id"], "starts_at": at(monday + timedelta(days=70), "09:00")},
        headers=bearer(me.token),
    )
    assert far.status_code == 422 and error_code(far) == "booking_too_far_ahead"

    confirmed = await act(client, t, sid, "confirm")
    assert confirmed.status_code == 200 and confirmed.json()["booking_state"] == "confirmed"
    assert (await act(client, t, sid, "confirm")).status_code == 409
    moved = await client.post(
        url(me, f"/me/training-sessions/{sid}/reschedule"),
        json={"starts_at": at(monday, "10:30"), "duration_minutes": 45, "reason": "Traffic"},
        headers=bearer(me.token),
    )
    assert moved.status_code == 200 and moved.json()["booking_state"] == "pending_confirmation"
    assert moved.json()["duration_minutes"] == 45
    assert (
        await client.post(
            url(me, f"/me/training-sessions/{sid}/cancel"), json={}, headers=bearer(me.token)
        )
    ).status_code == 422
    cancelled = await client.post(
        url(me, f"/me/training-sessions/{sid}/cancel"),
        json={"reason": "Feeling unwell"},
        headers=bearer(me.token),
    )
    assert (
        cancelled.json()["status"] == "cancelled"
        and cancelled.json()["cancel_reason"] == "Feeling unwell"
    )
    detail = (
        await client.get(url(w.owner, f"/training-sessions/{sid}"), headers=bearer(w.owner.token))
    ).json()
    assert [e["action"] for e in detail["history"]] == [
        "cancelled",
        "rescheduled",
        "confirmed",
        "booked",
    ]
    rescheduled = detail["history"][1]["details"]
    assert rescheduled["from_starts_at"].startswith(str(monday)) and rescheduled["by"] == "member"
    assert (
        await act(client, w.owner, sid, "cancel", {"reason": "again please"})
    ).status_code == 409

    # Outcomes only once a session has started; member changes close 2 hours before.
    soon = await book(
        client,
        manager,
        trainer_id=w.trainer["id"],
        member_id=m["id"],
        starts_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        override_reason="Walk-in slot",
    )
    soon_id = soon.json()["id"]
    assert (await act(client, w.owner, soon_id, "complete")).status_code == 409
    late_cancel = await client.post(
        url(me, f"/me/training-sessions/{soon_id}/cancel"),
        json={"reason": "Changed my mind"},
        headers=bearer(me.token),
    )
    assert late_cancel.status_code == 409 and error_code(late_cancel) == "change_window_closed"
    await db_execute(
        "UPDATE training_sessions SET starts_at = starts_at - interval '2 hours', "
        "ends_at = ends_at - interval '2 hours' WHERE id = :id",
        id=soon_id,
    )
    done = await act(client, t, soon_id, "complete", {"notes": "Great progress"})
    assert (
        done.status_code == 200
        and done.json()["status"] == "completed"
        and done.json()["completed_at"]
    )
    assert done.json()["history"][0]["reason"] == "Great progress"
    assert (await act(client, t, soon_id, "no-show")).status_code == 409

    upcoming = (await client.get(url(me, "/me/training-sessions"), headers=bearer(me.token))).json()
    past = (
        await client.get(
            url(me, "/me/training-sessions"), params={"when": "past"}, headers=bearer(me.token)
        )
    ).json()
    assert upcoming["total"] == 1 and past["total"] == 1


async def test_slots_time_zones_and_daylight_saving(client: AsyncClient) -> None:
    w = await world(client)
    h = bearer(w.owner.token)
    m = await paying_member(client, w)
    # 2027-03-14 is the US spring-forward Sunday: 02:00-03:00 local does not exist.
    resp = await client.get(
        url(w.owner, "/training-sessions-slots"),
        headers=h,
        params={
            "trainer_id": w.trainer["id"],
            "date_from": "2027-03-14",
            "date_to": "2027-03-21",
            "duration_minutes": 60,
            "step_minutes": 60,
        },
    )
    assert resp.status_code == 200, resp.text
    starts = [s["starts_at"] for s in resp.json()["slots"]]
    assert starts == [
        "2027-03-14T06:00:00Z",
        "2027-03-14T07:00:00Z",  # 01:00 EST, 03:00 EDT (02:00 skipped)
        "2027-03-15T13:00:00Z",
        "2027-03-15T14:00:00Z",
        "2027-03-15T15:00:00Z",  # Mon 09-11 EDT
        "2027-03-17T18:00:00Z",
        "2027-03-17T19:00:00Z",  # Wednesday 14:00/15:00 EDT
        "2027-03-21T05:00:00Z",
        "2027-03-21T06:00:00Z",
        "2027-03-21T07:00:00Z",  # Sunday EDT
    ]
    # The same 09:00 local start is 14:00Z in winter and 13:00Z in summer.
    winter = await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=m["id"],
        starts_at="2027-01-04T14:00:00Z",
    )
    summer = await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=m["id"],
        starts_at="2027-07-05T13:00:00Z",
    )
    assert winter.status_code == 201 and summer.status_code == 201
    late_summer = await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=m["id"],
        starts_at="2027-07-05T15:30:00Z",
    )
    assert late_summer.status_code == 409  # 11:30-12:30 EDT runs past 12:00
    # Across the DST jump: 01:30 EST + 60 min ends at 03:30 EDT, inside the 01:00-04:00 slot.
    across = await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=m["id"],
        starts_at="2027-03-14T06:30:00Z",
    )
    assert across.status_code == 201, across.text
    after = await client.get(
        url(w.owner, "/training-sessions-slots"),
        headers=h,
        params={
            "trainer_id": w.trainer["id"],
            "date_from": "2027-03-14",
            "date_to": "2027-03-14",
            "step_minutes": 60,
        },
    )
    assert after.json()["slots"] == []  # both slots overlap the booked session
    too_long = await client.get(
        url(w.owner, "/training-sessions-slots"),
        headers=h,
        params={"trainer_id": w.trainer["id"], "date_from": "2027-01-01", "date_to": "2027-03-01"},
    )
    assert too_long.status_code == 422


async def test_permissions_and_isolation(client: AsyncClient) -> None:
    w = await world(client)
    rival = await create_owner(client, "bravo")
    desk = await add_staff(client, w.owner, role="receptionist")
    other, other_token = await trainer_login(client, w.owner)
    await client.put(
        url(w.owner, f"/trainers/{other['id']}/availability"),
        json={"slots": HOURS},
        headers=bearer(w.owner.token),
    )
    t = as_member(w.trainer_token, w.owner.gym_id)
    t2 = as_member(other_token, w.owner.gym_id)
    asha, bina = await paying_member(client, w, "Asha"), await paying_member(client, w, "Bina")
    await link(client, w.owner, w.trainer["id"], asha["id"])
    monday = next_monday()

    by_trainer = await book(
        client, t, trainer_id=w.trainer["id"], member_id=asha["id"], starts_at=at(monday, "09:00")
    )
    assert by_trainer.status_code == 201
    sid = by_trainer.json()["id"]
    assert (
        await book(
            client,
            t,
            trainer_id=w.trainer["id"],
            member_id=bina["id"],
            starts_at=at(monday, "10:00"),
        )
    ).status_code == 403
    assert (
        await book(
            client, t, trainer_id=other["id"], member_id=asha["id"], starts_at=at(monday, "10:00")
        )
    ).status_code == 403
    by_desk = await book(
        client, desk, trainer_id=other["id"], member_id=bina["id"], starts_at=at(monday, "09:00")
    )
    assert by_desk.status_code == 201
    mine = (await client.get(url(t, "/training-sessions"), headers=bearer(w.trainer_token))).json()
    assert [s["id"] for s in mine["items"]] == [sid]
    assert set(mine["items"][0]["member"]) == {"id", "full_name", "member_code"}
    hidden = await client.get(url(t2, f"/training-sessions/{sid}"), headers=bearer(other_token))
    assert hidden.status_code == 404
    assert (await act(client, t2, sid, "cancel", {"reason": "Not my session"})).status_code == 404
    assert (await client.get(url(desk, "/training-sessions"), headers=bearer(desk.token))).json()[
        "total"
    ] == 2

    bina_login = await member_login(client, w.owner, bina)
    own = (
        await client.get(url(bina_login, "/me/training-sessions"), headers=bearer(bina_login.token))
    ).json()
    assert own["total"] == 1 and own["items"][0]["trainer_name"] == other["full_name"]
    assert (
        await client.get(
            url(bina_login, f"/me/training-sessions/{sid}"), headers=bearer(bina_login.token)
        )
    ).status_code == 404
    assert (
        await client.post(
            url(bina_login, f"/me/training-sessions/{sid}/cancel"),
            json={"reason": "Not mine"},
            headers=bearer(bina_login.token),
        )
    ).status_code == 404
    assert (
        await client.get(url(bina_login, "/training-sessions"), headers=bearer(bina_login.token))
    ).status_code == 403
    slots = await client.get(
        url(bina_login, "/training-sessions-slots"),
        params={"trainer_id": other["id"]},
        headers=bearer(bina_login.token),
    )
    assert slots.status_code == 200

    assert (
        await client.get(url(w.owner, f"/training-sessions/{sid}"), headers=bearer(rival.token))
    ).status_code == 404
    cross = await client.get(url(rival, f"/training-sessions/{sid}"), headers=bearer(rival.token))
    assert cross.status_code == 404 and error_code(cross) == "session_not_found"
    assert (
        await client.get(
            url(rival, "/training-sessions-slots"),
            params={"trainer_id": w.trainer["id"]},
            headers=bearer(rival.token),
        )
    ).status_code == 404
    await client.post(
        url(w.owner, f"/trainers/{other['id']}/status"),
        json={"status": "suspended", "reason": "Review"},
        headers=bearer(w.owner.token),
    )
    bookable = (
        await client.get(url(bina_login, "/me/bookable-trainers"), headers=bearer(bina_login.token))
    ).json()
    assert [x["id"] for x in bookable] == [w.trainer["id"]]
