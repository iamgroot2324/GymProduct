"""Workout tracking (Milestone 5, stage 6): sessions, set logging, assigned-version integrity,
immutability of finished workouts, personal records, RBAC, isolation and concurrency."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest
from httpx import AsyncClient, Response
from sqlalchemy.exc import DBAPIError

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
from tests.integration.test_attendance import member_login
from tests.integration.test_trainers import trainer_login
from tests.integration.test_workout_assignments import (
    as_member,
    assign,
    link,
    member,
    published_plan,
)


@dataclass
class World:
    owner: Member
    me: Member
    member: dict[str, Any]
    plan: dict[str, Any]
    assignment: dict[str, Any]


async def world(client: AsyncClient, label: str = "alpha") -> World:
    owner = await create_owner(client, label)
    m = await member(client, owner)
    plan = await published_plan(client, owner)
    a = (await assign(client, owner, member_id=m["id"], plan_id=plan["id"])).json()
    me = await member_login(client, owner, m)
    return World(owner, me, m, plan, a)


def url(actor: Member, path: str) -> str:
    return f"{API}/gyms/{actor.gym_id}{path}"


async def start(client: AsyncClient, w: World, day: int = 1) -> Response:
    return await client.post(
        url(w.me, "/me/workouts"),
        json={"assignment_id": w.assignment["id"], "day_number": day},
        headers=bearer(w.me.token),
    )


async def put_set(
    client: AsyncClient, w: World, wid: str, eid: str, n: int, **values: Any
) -> Response:
    return await client.put(
        url(w.me, f"/me/workouts/{wid}/exercises/{eid}/sets/{n}"),
        json=values,
        headers=bearer(w.me.token),
    )


async def post(client: AsyncClient, w: World, path: str, body: Any = None) -> Response:
    return await client.post(url(w.me, path), json=body or {}, headers=bearer(w.me.token))


async def test_start_record_complete_and_history(client: AsyncClient) -> None:
    w = await world(client)
    h = bearer(w.me.token)
    started = await start(client, w, 3)
    assert started.status_code == 201, started.text
    wo = started.json()
    assert (wo["status"], wo["day_number"], wo["day_title"], wo["plan_version"]) == (
        "in_progress",
        3,
        "Upper body",
        1,
    )
    names = [e["exercise"]["name"] for e in wo["exercises"]]
    assert names == ["Barbell Bench Press", "Plank"] and [
        e["position"] for e in wo["exercises"]
    ] == [1, 2]
    bench, plank = wo["exercises"]
    assert bench["planned"]["sets"] == 3 and bench["status"] is None and bench["sets"] == []
    assert plank["planned"]["duration_seconds"] == 45

    current = await client.get(url(w.me, "/me/workouts/current"), headers=h)
    assert current.status_code == 200 and current.json()["id"] == wo["id"]

    for n, (reps, kg) in enumerate([(10, "40"), (8, "45.5"), (6, "50")], start=1):
        resp = await put_set(client, w, wo["id"], bench["id"], n, reps=reps, weight_kg=kg)
        assert resp.status_code == 200, resp.text
    done = await post(client, w, f"/me/workouts/{wo['id']}/exercises/{bench['id']}/complete")
    assert done.json()["exercises"][0]["status"] == "completed"
    await put_set(client, w, wo["id"], plank["id"], 1, duration_seconds=50)
    skipped = await post(
        client, w, f"/me/workouts/{wo['id']}/exercises/{plank['id']}/skip", {"reason": "Wrist"}
    )
    assert skipped.status_code == 200 and skipped.json()["exercises"][1]["skip_reason"] == "Wrist"

    completed = await post(client, w, f"/me/workouts/{wo['id']}/complete", {"notes": "Felt strong"})
    assert completed.status_code == 200
    body = completed.json()
    assert (body["status"], body["notes"]) == ("completed", "Felt strong") and body["completed_at"]
    assert body["totals"] == {
        "exercises_total": 2,
        "exercises_completed": 1,
        "exercises_skipped": 1,
        "sets_recorded": 4,
        "total_volume_kg": "1064.00",
    }
    planned_vs_actual = body["exercises"][0]
    assert planned_vs_actual["planned"]["reps_min"] == 8
    assert [s["weight_kg"] for s in planned_vs_actual["sets"]] == ["40.00", "45.50", "50.00"]

    assert (await client.get(url(w.me, "/me/workouts/current"), headers=h)).status_code == 204
    history = (await client.get(url(w.me, "/me/workouts"), headers=h)).json()
    assert history["total"] == 1 and history["items"][0]["totals"]["sets_recorded"] == 4
    detail = await client.get(url(w.me, f"/me/workouts/{wo['id']}"), headers=h)
    assert detail.json()["exercises"] == body["exercises"]

    rest = await start(client, w, 2)
    assert rest.status_code == 422 and error_code(rest) == "rest_day"
    assert (await start(client, w, 6)).status_code == 404


async def test_duplicate_sessions_and_abandon(client: AsyncClient) -> None:
    w = await world(client)
    first = (await start(client, w, 1)).json()
    dup = await start(client, w, 3)
    assert dup.status_code == 409 and error_code(dup) == "workout_in_progress"
    assert dup.json()["error"]["details"][0]["message"] == first["id"]
    await post(client, w, f"/me/workouts/{first['id']}/complete")
    again = await start(client, w, 1)
    assert again.status_code == 409 and error_code(again) == "day_already_logged"

    upper = (await start(client, w, 3)).json()
    abandoned = await post(client, w, f"/me/workouts/{upper['id']}/abandon")
    assert abandoned.json()["status"] == "abandoned"
    restarted = await start(client, w, 3)
    assert restarted.status_code == 201
    history = (await client.get(url(w.me, "/me/workouts"), headers=bearer(w.me.token))).json()
    assert sorted(i["status"] for i in history["items"]) == [
        "abandoned",
        "completed",
        "in_progress",
    ]

    # Inactive plans cannot be trained.
    await post(client, w, f"/me/workouts/{restarted.json()['id']}/abandon")
    await client.post(
        url(w.owner, f"/workout-assignments/{w.assignment['id']}/pause"),
        json={"reason": "Holiday break"},
        headers=bearer(w.owner.token),
    )
    paused = await start(client, w, 3)
    assert paused.status_code == 409 and error_code(paused) == "assignment_not_active"


async def test_workout_uses_the_assigned_version(client: AsyncClient) -> None:
    w = await world(client)
    oh = bearer(w.owner.token)
    pid = w.plan["id"]
    started = await client.post(
        url(w.owner, f"/workout-plans/{pid}/new-version"),
        json={"revision": w.plan["revision"]},
        headers=oh,
    )
    entry = started.json()["draft"]["days"][2]["items"][0]
    edited = await client.patch(
        url(w.owner, f"/workout-plans/{pid}/draft/exercises/{entry['key']}"),
        json={
            "revision": started.json()["revision"],
            "item": {"exercise_id": entry["exercise"]["id"], "sets": 9, "reps_min": 2},
        },
        headers=oh,
    )
    await client.post(
        url(w.owner, f"/workout-plans/{pid}/publish"),
        json={"revision": edited.json()["revision"]},
        headers=oh,
    )
    wo = (await start(client, w, 3)).json()
    assert wo["plan_version"] == 1 and wo["exercises"][0]["planned"]["sets"] == 3
    stored = await db_scalar(
        "SELECT v.version FROM workout_logs l JOIN workout_plan_days d ON d.id = l.day_id "
        "JOIN workout_plan_versions v ON v.id = d.version_id WHERE l.id = :id",
        id=wo["id"],
    )
    assert stored == 1


async def test_set_logging_validation_and_upserts(client: AsyncClient) -> None:
    w = await world(client)
    wo = (await start(client, w, 3)).json()
    bench, plank = wo["exercises"]
    for bad in (
        {},
        {"reps": -1},
        {"weight_kg": "1000.01"},
        {"duration_seconds": 14401},
        {"reps": 5, "extra": 1},
        {"reps": "many"},
    ):
        assert (await put_set(client, w, wo["id"], bench["id"], 1, **bad)).status_code == 422, bad
    assert (await put_set(client, w, wo["id"], bench["id"], 51, reps=5)).status_code == 422
    too_far = await put_set(client, w, wo["id"], bench["id"], 14, reps=5)
    assert too_far.status_code == 422 and error_code(too_far) == "set_number_out_of_range"
    await put_set(client, w, wo["id"], bench["id"], 1, reps=5, weight_kg="40")
    fixed = await put_set(client, w, wo["id"], bench["id"], 1, reps=7, weight_kg="42.5")
    sets = fixed.json()["exercises"][0]["sets"]
    assert len(sets) == 1 and (sets[0]["reps"], sets[0]["weight_kg"]) == (7, "42.50")

    await post(client, w, f"/me/workouts/{wo['id']}/exercises/{plank['id']}/skip")
    blocked = await put_set(client, w, wo["id"], plank["id"], 1, duration_seconds=30)
    assert blocked.status_code == 409 and error_code(blocked) == "exercise_skipped"
    twice = await post(client, w, f"/me/workouts/{wo['id']}/exercises/{plank['id']}/skip")
    assert twice.status_code == 409
    unknown = await put_set(client, w, wo["id"], "00000000-0000-0000-0000-000000000000", 1, reps=1)
    assert unknown.status_code == 404 and error_code(unknown) == "workout_exercise_not_found"


async def test_finished_workouts_are_immutable(client: AsyncClient) -> None:
    w = await world(client)
    wo = (await start(client, w, 3)).json()
    bench = wo["exercises"][0]
    await put_set(client, w, wo["id"], bench["id"], 1, reps=5, weight_kg="40")
    await post(client, w, f"/me/workouts/{wo['id']}/complete")
    for resp in (
        await put_set(client, w, wo["id"], bench["id"], 1, reps=50, weight_kg="400"),
        await put_set(client, w, wo["id"], bench["id"], 2, reps=5),
        await post(client, w, f"/me/workouts/{wo['id']}/exercises/{bench['id']}/complete"),
        await post(client, w, f"/me/workouts/{wo['id']}/complete"),
        await post(client, w, f"/me/workouts/{wo['id']}/abandon"),
    ):
        assert resp.status_code == 409 and error_code(resp) == "workout_finished"
    # The database refuses changes too, even for the schema owner.
    for sql in (
        "UPDATE workout_set_logs SET reps = 99",
        "UPDATE workout_logs SET status = 'abandoned'",
        "UPDATE workout_exercise_logs SET status = 'skipped'",
    ):
        with pytest.raises(DBAPIError, match="finished workouts cannot be changed"):
            await db_execute(sql)
    assert await db_scalar("SELECT reps FROM workout_set_logs") == 5


async def test_progress_and_personal_records(client: AsyncClient) -> None:
    w = await world(client)
    h = bearer(w.me.token)
    # Older workout (backdated while still in progress), then today's.
    old = (await start(client, w, 3)).json()
    await db_execute(
        "UPDATE workout_logs SET workout_date = workout_date - 8 WHERE id = :id", id=old["id"]
    )
    bench_old, plank_old = old["exercises"]
    await put_set(client, w, old["id"], bench_old["id"], 1, reps=5, weight_kg="60")
    await put_set(client, w, old["id"], bench_old["id"], 2, reps=12, weight_kg="40")
    await put_set(client, w, old["id"], plank_old["id"], 1, duration_seconds=60)
    await post(client, w, f"/me/workouts/{old['id']}/complete")

    new = (await start(client, w, 3)).json()
    bench_new, plank_new = new["exercises"]
    await put_set(client, w, new["id"], bench_new["id"], 1, reps=3, weight_kg="62.5")
    await put_set(client, w, new["id"], bench_new["id"], 2, reps=0, weight_kg="70")  # failed rep
    await put_set(client, w, new["id"], plank_new["id"], 1, duration_seconds=90)
    await post(client, w, f"/me/workouts/{new['id']}/exercises/{plank_new['id']}/skip")
    await post(client, w, f"/me/workouts/{new['id']}/complete")

    # Abandoned workouts never count.
    lower = (await start(client, w, 1)).json()
    await put_set(client, w, lower["id"], lower["exercises"][0]["id"], 1, reps=1, weight_kg="500")
    await post(client, w, f"/me/workouts/{lower['id']}/abandon")

    progress = (await client.get(url(w.me, "/me/progress"), headers=h)).json()
    assert (
        progress["completed_total"],
        progress["completed_last_7_days"],
        progress["completed_last_30_days"],
        progress["abandoned_last_30_days"],
    ) == (2, 1, 2, 1)
    assert progress["weekly_target"] == 2 and len(progress["weekly"]) == 8
    assert sum(week["completed"] for week in progress["weekly"]) == 2
    records = {r["exercise"]["name"]: r for r in progress["personal_records"]}
    assert set(records) == {"Barbell Bench Press", "Plank"}
    bench = records["Barbell Bench Press"]
    assert (bench["heaviest_kg"], bench["heaviest_reps"], bench["most_reps"]) == ("62.50", 3, 12)
    # Today's plank was skipped, so its 90 s set is excluded.
    assert records["Plank"]["longest_seconds"] == 60

    history = (
        await client.get(url(w.me, f"/me/progress/exercises/{bench['exercise']['id']}"), headers=h)
    ).json()
    assert [(p["sets"], p["best_weight_kg"], p["volume_kg"]) for p in history] == [
        (2, "60.00", "780.00"),
        (2, "62.50", "187.50"),
    ]


async def test_permissions_and_isolation(client: AsyncClient) -> None:
    w = await world(client)
    rival = await create_owner(client, "bravo")
    manager = await add_staff(client, w.owner, role="manager")
    desk = await add_staff(client, w.owner, role="receptionist")
    trainer, token = await trainer_login(client, w.owner)
    t = as_member(token, w.owner.gym_id)
    wo = (await start(client, w, 3)).json()
    mid = w.member["id"]

    other = await member(client, w.owner, "Bina")
    other_login = await member_login(client, w.owner, other)
    assert (
        await client.get(url(w.me, f"/me/workouts/{wo['id']}"), headers=bearer(other_login.token))
    ).status_code == 404
    steal = await client.post(
        url(w.me, "/me/workouts"),
        json={"assignment_id": w.assignment["id"], "day_number": 1},
        headers=bearer(other_login.token),
    )
    assert steal.status_code == 404 and error_code(steal) == "assignment_not_found"
    hijack = await client.put(
        url(w.me, f"/me/workouts/{wo['id']}/exercises/{wo['exercises'][0]['id']}/sets/1"),
        json={"reps": 1},
        headers=bearer(other_login.token),
    )
    assert hijack.status_code == 404

    assert (
        await client.get(url(manager, f"/members/{mid}/workouts"), headers=bearer(manager.token))
    ).json()["total"] == 1
    assert (
        await client.get(url(desk, f"/members/{mid}/workouts"), headers=bearer(desk.token))
    ).status_code == 403
    unlinked = await client.get(url(t, f"/members/{mid}/workouts"), headers=bearer(token))
    assert unlinked.status_code == 403 and error_code(unlinked) == "member_not_linked_to_trainer"
    await link(client, w.owner, trainer["id"], mid)
    seen = await client.get(url(t, f"/members/{mid}/workouts/{wo['id']}"), headers=bearer(token))
    assert seen.status_code == 200 and seen.json()["id"] == wo["id"]
    assert (
        await client.get(url(t, f"/members/{mid}/progress"), headers=bearer(token))
    ).status_code == 200
    # Staff endpoints are not for members; self endpoints are not for staff.
    assert (
        await client.get(url(w.me, f"/members/{mid}/workouts"), headers=bearer(w.me.token))
    ).status_code == 403
    assert (
        await client.get(url(w.owner, "/me/workouts"), headers=bearer(w.owner.token))
    ).status_code == 403
    # Other gyms see nothing.
    assert (
        await client.get(url(w.owner, f"/members/{mid}/workouts"), headers=bearer(rival.token))
    ).status_code == 404
    cross = await client.get(url(rival, f"/members/{mid}/workouts"), headers=bearer(rival.token))
    assert cross.status_code == 404 and error_code(cross) == "member_not_found"


async def test_concurrent_starts_set_updates_and_completion(client: AsyncClient) -> None:
    w = await world(client)
    starts = await asyncio.gather(*(start(client, w, 3) for _ in range(3)))
    assert sorted(r.status_code for r in starts) == [201, 409, 409]
    wo = next(r for r in starts if r.status_code == 201).json()
    bench = wo["exercises"][0]
    updates = await asyncio.gather(
        *(put_set(client, w, wo["id"], bench["id"], 1, reps=r) for r in range(1, 6))
    )
    assert all(r.status_code == 200 for r in updates)
    assert await db_scalar("SELECT count(*) FROM workout_set_logs") == 1
    finishes = await asyncio.gather(
        post(client, w, f"/me/workouts/{wo['id']}/complete"),
        post(client, w, f"/me/workouts/{wo['id']}/complete"),
    )
    assert sorted(r.status_code for r in finishes) == [200, 409]
    assert await db_scalar("SELECT count(*) FROM workout_logs WHERE status = 'completed'") == 1
