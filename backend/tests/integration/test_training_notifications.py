"""Notifications and reminders (Milestone 5, stage 8): event notifications, personal inbox
(unread/read, ownership), isolation, deduplication, failure isolation, scheduled reminders
(time zones, cancelled sessions) and the Celery task's retries."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest import mock
from zoneinfo import ZoneInfo

from httpx import AsyncClient
from sqlalchemy.exc import OperationalError

from app.jobs import training_notifications
from app.services import notify
from tests.integration.conftest import ApiFactory
from tests.integration.helpers import (
    API,
    Member,
    bearer,
    create_owner,
    db_execute,
    db_scalar,
    error_code,
    pay,
    sell,
)
from tests.integration.test_attendance import member_login
from tests.integration.test_training_sessions import (
    World,
    act,
    at,
    book,
    next_monday,
    paying_member,
    world,
)
from tests.integration.test_workout_assignments import as_member, assign, link, published_plan

NY = ZoneInfo("America/New_York")


def url(actor: Member, path: str) -> str:
    return f"{API}/gyms/{actor.gym_id}{path}"


async def inbox(client: AsyncClient, actor: Member, **params: Any) -> dict[str, Any]:
    resp = await client.get(
        url(actor, "/me/notifications"), params=params, headers=bearer(actor.token)
    )
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


def kinds(page: dict[str, Any]) -> list[str]:
    return [n["kind"] for n in page["items"]]


async def unread(client: AsyncClient, actor: Member) -> int:
    resp = await client.get(
        url(actor, "/me/notifications/unread-count"), headers=bearer(actor.token)
    )
    return int(resp.json()["unread"])


async def setup(client: AsyncClient) -> tuple[World, Member, Member, dict[str, Any]]:
    w = await world(client)
    m = await paying_member(client, w)
    me = await member_login(client, w.owner, m)
    trainer = as_member(w.trainer_token, w.owner.gym_id)
    return w, me, trainer, m


async def test_session_events_and_inbox(client: AsyncClient) -> None:
    w, me, trainer, m = await setup(client)
    monday = next_monday()
    booked = await client.post(
        url(me, "/me/training-sessions"),
        json={"trainer_id": w.trainer["id"], "starts_at": at(monday, "09:00")},
        headers=bearer(me.token),
    )
    sid = booked.json()["id"]
    t_inbox = await inbox(client, trainer)
    assert kinds(t_inbox) == ["session_confirmation_requested"]
    local = datetime(monday.year, monday.month, monday.day, 9, tzinfo=NY).strftime(
        "%a %d %b %Y, %H:%M"
    )
    assert local in t_inbox["items"][0]["subject"]  # gym time zone, not UTC
    assert (
        t_inbox["items"][0]["related_type"] == "training_session"
        and t_inbox["items"][0]["related_id"] == sid
    )
    assert (await inbox(client, me))["total"] == 0  # the member acted: nothing for them

    await act(client, trainer, sid, "confirm")
    assert kinds(await inbox(client, me)) == ["session_confirmed"]
    assert await unread(client, me) == 1
    await client.post(
        url(me, f"/me/training-sessions/{sid}/cancel"),
        json={"reason": "Feeling unwell"},
        headers=bearer(me.token),
    )
    t_inbox = await inbox(client, trainer)
    assert kinds(t_inbox) == ["session_cancelled", "session_confirmation_requested"]
    assert "Feeling unwell" in t_inbox["items"][0]["body"]

    staff_booked = (
        await book(
            client,
            w.owner,
            trainer_id=w.trainer["id"],
            member_id=m["id"],
            starts_at=at(monday, "10:00"),
        )
    ).json()
    assert kinds(await inbox(client, me))[0] == "session_booked"
    assert kinds(await inbox(client, trainer))[0] == "session_booked"
    # The trainer reschedules: the member hears about it, the trainer (who acted) does not.
    trainer_before = (await inbox(client, trainer))["total"]
    await act(
        client,
        trainer,
        staff_booked["id"],
        "reschedule",
        {"starts_at": at(monday, "11:00"), "duration_minutes": 60},
    )
    assert kinds(await inbox(client, me))[0] == "session_rescheduled"
    assert (await inbox(client, trainer))["total"] == trainer_before

    # Read state.
    first = (await inbox(client, me))["items"][0]
    marked = await client.post(
        url(me, f"/me/notifications/{first['id']}/read"), headers=bearer(me.token)
    )
    assert marked.status_code == 200 and marked.json()["read_at"]
    assert await unread(client, me) == 2
    assert (await inbox(client, me, unread="true"))["total"] == 2
    assert (
        await client.post(url(me, "/me/notifications/read-all"), headers=bearer(me.token))
    ).status_code == 204
    assert await unread(client, me) == 0


async def test_no_show_assignment_and_plan_update_notifications(client: AsyncClient) -> None:
    w, me, trainer, m = await setup(client)
    await link(client, w.owner, w.trainer["id"], m["id"])
    plan = await published_plan(client, w.owner)
    assigned = await assign(
        client,
        w.owner,
        member_id=m["id"],
        plan_id=plan["id"],
        trainer_id=w.trainer["id"],
        kind="personal",
    )
    note = (await inbox(client, me))["items"][0]
    assert note["kind"] == "workout_assigned" and note["related_id"] == assigned.json()["id"]

    h = bearer(w.owner.token)
    started = await client.post(
        url(w.owner, f"/workout-plans/{plan['id']}/new-version"),
        json={"revision": plan["revision"]},
        headers=h,
    )
    await client.post(
        url(w.owner, f"/workout-plans/{plan['id']}/publish"),
        json={"revision": started.json()["revision"]},
        headers=h,
    )
    update = (await inbox(client, trainer))["items"][0]
    assert update["kind"] == "workout_plan_updated" and "version 2" in update["subject"]

    soon = await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=m["id"],
        starts_at=(datetime.now(UTC) + timedelta(hours=3)).isoformat(),
        override_reason="Extra slot",
    )
    await db_execute(
        "UPDATE training_sessions SET starts_at = starts_at - interval '4 hours', "
        "ends_at = ends_at - interval '4 hours' WHERE id = :id",
        id=soon.json()["id"],
    )
    await act(client, trainer, soon.json()["id"], "no-show")
    assert (await inbox(client, me))["items"][0]["kind"] == "session_missed"
    # Members without an app login get no in-app rows (and no email without consent).
    offline = await paying_member(client, w, "Offline")
    await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=offline["id"],
        starts_at=at(next_monday(), "09:00"),
    )
    assert (
        await db_scalar("SELECT count(*) FROM notifications WHERE member_id = :m", m=offline["id"])
        == 0
    )


async def test_ownership_isolation_and_staff_inbox_separation(client: AsyncClient) -> None:
    w, me, trainer, m = await setup(client)
    rival = await create_owner(client, "bravo")
    other = await paying_member(client, w, "Other")
    other_login = await member_login(client, w.owner, other)
    await book(
        client,
        w.owner,
        trainer_id=w.trainer["id"],
        member_id=m["id"],
        starts_at=at(next_monday(), "09:00"),
    )
    mine = (await inbox(client, me))["items"][0]
    for intruder in (other_login, trainer, w.owner):
        resp = await client.post(
            url(intruder, f"/me/notifications/{mine['id']}/read"), headers=bearer(intruder.token)
        )
        assert resp.status_code == 404 and error_code(resp) == "notification_not_found"
    assert (await inbox(client, other_login))["total"] == 0
    # The gym-wide staff inbox does not show members' or trainers' personal notifications...
    staff = await client.get(url(w.owner, "/notifications"), headers=bearer(w.owner.token))
    assert all(n["kind"] not in ("session_booked",) for n in staff.json()["items"])
    blocked = await client.post(
        url(w.owner, f"/notifications/{mine['id']}/read"), headers=bearer(w.owner.token)
    )
    assert blocked.status_code == 404
    # ...and other gyms see nothing.
    assert (
        await client.get(url(w.owner, "/me/notifications"), headers=bearer(rival.token))
    ).status_code == 404
    assert (await inbox(client, rival))["total"] == 0
    assert (
        await db_scalar("SELECT read_at FROM notifications WHERE id = :id", id=mine["id"]) is None
    )
    # Members manage their own email consent; staff accounts have none here.
    pref = await client.put(
        url(me, "/me/notification-preferences"),
        json={"email_reminders": True},
        headers=bearer(me.token),
    )
    assert pref.status_code == 200 and pref.json() == {"email_reminders": True, "has_email": True}
    assert (
        await client.get(
            url(trainer, "/me/notification-preferences"), headers=bearer(w.trainer_token)
        )
    ).status_code == 403


async def test_notification_failure_never_blocks_the_booking(client: AsyncClient) -> None:
    w, _me, _trainer, m = await setup(client)

    async def broken(*_args: Any, **_kwargs: Any) -> int:
        raise RuntimeError("notification store unavailable")

    with mock.patch.object(notify, "write", broken):
        resp = await book(
            client,
            w.owner,
            trainer_id=w.trainer["id"],
            member_id=m["id"],
            starts_at=at(next_monday(), "09:00"),
        )
    assert resp.status_code == 201, resp.text
    assert await db_scalar("SELECT count(*) FROM training_sessions") == 1
    assert await db_scalar("SELECT count(*) FROM notifications") == 0
    assert await db_scalar("SELECT count(*) FROM training_session_events") == 1


async def test_scheduled_reminders_dedupe_cancelled_and_time_zones(make_api: ApiFactory) -> None:
    app, client = await make_api()
    w, me, trainer, m = await setup(client)
    settings, engine = app.state.settings, app.state.engine
    now = datetime.now(UTC)
    tomorrow = (
        await book(
            client,
            w.owner,
            trainer_id=w.trainer["id"],
            member_id=m["id"],
            starts_at=(now + timedelta(hours=20)).isoformat(),
            override_reason="Reminder test",
        )
    ).json()
    other = await paying_member(client, w, "Bina")
    cancelled = (
        await book(
            client,
            w.owner,
            trainer_id=w.trainer["id"],
            member_id=other["id"],
            starts_at=(now + timedelta(hours=10)).isoformat(),
            override_reason="Reminder test",
        )
    ).json()
    await act(client, w.owner, cancelled["id"], "cancel", {"reason": "Gym closed"})
    far = (
        await book(
            client,
            w.owner,
            trainer_id=w.trainer["id"],
            member_id=other["id"],
            starts_at=(now + timedelta(days=3)).isoformat(),
            override_reason="Reminder test",
        )
    ).json()

    await training_notifications(settings, engine=engine, now=now)
    reminders = (
        "SELECT count(*) FROM notifications WHERE kind = 'session_reminder' AND related_id = :s"
    )
    assert await db_scalar(reminders, s=tomorrow["id"]) == 2  # member + trainer
    assert await db_scalar(reminders, s=cancelled["id"]) == 0
    assert await db_scalar(reminders, s=far["id"]) == 0
    await training_notifications(settings, engine=engine, now=now)
    assert await db_scalar(reminders, s=tomorrow["id"]) == 2  # deduplicated
    # Moving the session produces a fresh reminder for the new time.
    await act(
        client,
        w.owner,
        tomorrow["id"],
        "reschedule",
        {
            "starts_at": (now + timedelta(hours=21)).isoformat(),
            "duration_minutes": 60,
            "override_reason": "Moved",
        },
    )
    await training_notifications(settings, engine=engine, now=now)
    assert await db_scalar(reminders, s=tomorrow["id"]) == 4
    # A session that ended without an outcome reminds its trainer.
    await training_notifications(settings, engine=engine, now=now + timedelta(days=1, hours=1))
    assert "session_unconfirmed" in kinds(await inbox(client, trainer))

    # Workout reminders follow the gym's local hours (06:00 New York: none; 08:00: sent once).
    plan = await published_plan(client, w.owner)
    await assign(client, w.owner, member_id=m["id"], plan_id=plan["id"])
    today = datetime.now(NY).date()
    six = datetime(today.year, today.month, today.day, 6, tzinfo=NY).astimezone(UTC)
    eight = datetime(today.year, today.month, today.day, 8, tzinfo=NY).astimezone(UTC)
    workout = "SELECT count(*) FROM notifications WHERE kind = 'workout_reminder'"
    await training_notifications(settings, engine=engine, now=six)
    assert await db_scalar(workout) == 0
    await training_notifications(settings, engine=engine, now=eight)
    await training_notifications(settings, engine=engine, now=eight + timedelta(hours=1))
    assert await db_scalar(workout) == 1

    # Membership expiring (member app) and payment confirmation.
    await db_execute(
        "UPDATE member_subscriptions SET end_date = :d WHERE member_id = :m",
        d=today + timedelta(days=3),
        m=m["id"],
    )
    sale = await sell(
        client, w.owner, full_name="Payer", phone="+977 9841999999", email="payer@example.com"
    )
    payer = await member_login(client, w.owner, sale["member"])
    paid = await pay(client, w.owner, sale["invoice"]["id"], sale["invoice"]["total"])
    assert paid.status_code == 201, paid.text
    await training_notifications(settings, engine=engine)
    assert "membership_expiring" in kinds(await inbox(client, me))
    payment_note = (await inbox(client, payer))["items"]
    assert any(n["kind"] == "payment_received" for n in payment_note)
    await training_notifications(settings, engine=engine)
    assert (
        await db_scalar("SELECT count(*) FROM notifications WHERE kind = 'payment_received'") == 1
    )


async def test_missed_workout_summary_uses_previous_local_week(make_api: ApiFactory) -> None:
    app, client = await make_api()
    w, me, _trainer, m = await setup(client)
    plan = await published_plan(client, w.owner)
    a = (await assign(client, w.owner, member_id=m["id"], plan_id=plan["id"])).json()
    today = datetime.now(NY).date()
    await db_execute(
        "UPDATE workout_assignments SET start_date = :d WHERE id = :id",
        d=today - timedelta(days=21),
        id=a["id"],
    )
    await training_notifications(app.state.settings, engine=app.state.engine)
    note = next(n for n in (await inbox(client, me))["items"] if n["kind"] == "workout_missed")
    assert "0 of 2" in note["body"]
    await training_notifications(app.state.settings, engine=app.state.engine)
    assert await db_scalar("SELECT count(*) FROM notifications WHERE kind = 'workout_missed'") == 1


def test_celery_task_retries_transient_failures() -> None:
    import app.jobs as jobs
    import app.worker as worker

    calls: list[int] = []

    async def flaky(_settings: Any, **_kwargs: Any) -> dict[str, dict[str, int]]:
        calls.append(1)
        if len(calls) == 1:
            raise OperationalError("SELECT 1", {}, Exception("database restarting"))
        return {"gym": {"created": 3}}

    with (
        mock.patch.object(jobs, "training_notifications", flaky),
        mock.patch.object(worker.training_notifications_task, "retry_backoff", False),
    ):
        result = worker.training_notifications_task.apply()
    assert len(calls) == 2 and result.successful() and result.result == {"gym": {"created": 3}}
    schedule = worker.celery_app.conf.beat_schedule["training-notifications"]
    assert schedule["task"] == "gymnexus.training_notifications"
