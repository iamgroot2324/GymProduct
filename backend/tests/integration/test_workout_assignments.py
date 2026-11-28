"""Member workout assignments (Milestone 5, stage 5): creation rules, published-version
requirement, version immutability, pause/resume/end, history, RBAC, member self-service,
tenant isolation and concurrency."""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta
from typing import Any

from httpx import AsyncClient, Response

from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    bearer,
    create_member,
    create_owner,
    db_scalar,
    error_code,
)
from tests.integration.test_attendance import member_login
from tests.integration.test_trainers import trainer_login
from tests.integration.test_workout_plans import create_plan


def url(actor: Member, path: str = "") -> str:
    return f"{API}/gyms/{actor.gym_id}{path}"


def as_member(token: str, gym_id: str, role: str = "trainer") -> Member:
    return Member(
        email="",
        user_id="",
        token=token,
        refresh_token=None,
        gym_id=gym_id,
        membership_id="",
        role=role,
    )


async def member(client: AsyncClient, owner: Member, name: str = "Asha") -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:8]
    return await create_member(
        client,
        owner,
        full_name=name,
        phone=f"+977 98{uuid.uuid4().int % 10**8:08d}",
        email=f"{name.lower()}.{suffix}@example.com",
    )


async def published_plan(client: AsyncClient, owner: Member, **extra: Any) -> dict[str, Any]:
    plan = await create_plan(client, owner, **extra)
    resp = await client.post(
        url(owner, f"/workout-plans/{plan['id']}/publish"),
        json={"revision": plan["revision"]},
        headers=bearer(owner.token),
    )
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


async def link(client: AsyncClient, owner: Member, trainer_id: str, member_id: str) -> None:
    resp = await client.post(
        url(owner, f"/trainers/{trainer_id}/members"),
        json={"member_id": member_id},
        headers=bearer(owner.token),
    )
    assert resp.status_code == 201, resp.text


async def assign(client: AsyncClient, actor: Member, **body: Any) -> Response:
    return await client.post(
        url(actor, "/workout-assignments"), json=body, headers=bearer(actor.token)
    )


async def act(client: AsyncClient, actor: Member, aid: str, action: str, body: Any) -> Response:
    return await client.post(
        url(actor, f"/workout-assignments/{aid}/{action}"), json=body, headers=bearer(actor.token)
    )


async def test_create_and_validation(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    rival = await create_owner(client, "bravo")
    trainer, token = await trainer_login(client, owner)
    other_trainer, _ = await trainer_login(client, owner)
    m = await member(client, owner)
    plan = await published_plan(client, owner)
    await link(client, owner, trainer["id"], m["id"])

    created = await assign(
        client,
        owner,
        member_id=m["id"],
        plan_id=plan["id"],
        kind="personal",
        trainer_id=trainer["id"],
        instructions="Warm up 10 minutes first.",
    )
    assert created.status_code == 201, created.text
    a = created.json()
    assert (a["status"], a["plan"]["version"], a["trainer"]["id"], a["kind"]) == (
        "active",
        1,
        trainer["id"],
        "personal",
    )
    start = date.fromisoformat(a["start_date"])
    assert date.fromisoformat(a["end_date"]) == start + timedelta(days=8 * 7 - 1)
    assert [e["action"] for e in a["history"]] == ["assigned"]
    assert a["plan_version"]["version"] == 1 and len(a["plan_version"]["content"]["days"]) == 3

    dup = await assign(client, owner, member_id=m["id"], plan_id=plan["id"])
    assert dup.status_code == 409 and error_code(dup) == "assignment_exists"

    m2 = await member(client, owner, "Bina")
    draft = await create_plan(client, owner, name="Unpublished")
    rival_member = await member(client, rival, "Rival")
    rival_plan = await published_plan(client, rival)
    cases: list[tuple[dict[str, Any], int, str]] = [
        ({"plan_id": draft["id"]}, 409, "plan_not_published"),
        ({"plan_id": plan["id"], "version": 9}, 404, "plan_version_not_found"),
        ({"plan_id": plan["id"], "kind": "personal"}, 422, "trainer_required"),
        (
            {"plan_id": plan["id"], "trainer_id": other_trainer["id"]},
            403,
            "member_not_linked_to_trainer",
        ),
        ({"plan_id": rival_plan["id"]}, 404, "workout_plan_not_found"),
        ({"plan_id": plan["id"], "trainer_id": str(uuid.uuid4())}, 404, "trainer_not_found"),
    ]
    for body, status_code, code in cases:
        resp = await assign(client, owner, member_id=m2["id"], **body)
        assert (resp.status_code, error_code(resp)) == (status_code, code), body
    foreign = await assign(client, owner, member_id=rival_member["id"], plan_id=plan["id"])
    assert foreign.status_code == 404 and error_code(foreign) == "member_not_found"
    for bad in (
        {"start_date": "2030-02-01", "end_date": "2030-01-01"},
        {"start_date": "2030-01-01", "end_date": "2033-01-01"},
        {"gym_id": owner.gym_id},
        {"kind": "group"},
    ):
        resp = await assign(client, owner, member_id=m2["id"], plan_id=plan["id"], **bad)
        assert resp.status_code == 422, bad

    # Archived plans and inactive trainers/members are refused.
    await client.post(
        url(owner, f"/workout-plans/{plan['id']}/archive"), headers=bearer(owner.token)
    )
    archived = await assign(client, owner, member_id=m2["id"], plan_id=plan["id"])
    assert archived.status_code == 409 and error_code(archived) == "plan_not_published"
    plan2 = await published_plan(client, owner, name="Second")
    await link(client, owner, other_trainer["id"], m2["id"])
    await client.post(
        url(owner, f"/trainers/{other_trainer['id']}/status"),
        json={"status": "suspended", "reason": "Review"},
        headers=bearer(owner.token),
    )
    inactive = await assign(
        client, owner, member_id=m2["id"], plan_id=plan2["id"], trainer_id=other_trainer["id"]
    )
    assert inactive.status_code == 409 and error_code(inactive) == "trainer_not_active"
    await client.post(
        url(owner, f"/members/{m2['id']}/status"),
        json={"status": "suspended", "reason": "Unpaid dues"},
        headers=bearer(owner.token),
    )
    suspended = await assign(client, owner, member_id=m2["id"], plan_id=plan2["id"])
    assert suspended.status_code == 409 and error_code(suspended) == "member_not_active"
    assert token  # trainer login stays usable for other tests


async def test_assigned_version_never_changes(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    h = bearer(owner.token)
    m = await member(client, owner)
    plan = await published_plan(client, owner)
    created = (await assign(client, owner, member_id=m["id"], plan_id=plan["id"])).json()
    v1_content = created["plan_version"]["content"]

    started = await client.post(
        url(owner, f"/workout-plans/{plan['id']}/new-version"),
        json={"revision": plan["revision"]},
        headers=h,
    )
    draft = started.json()["draft"]
    item_key = draft["days"][0]["items"][0]["key"]
    entry = draft["days"][0]["items"][0]
    edited = await client.patch(
        url(owner, f"/workout-plans/{plan['id']}/draft/exercises/{item_key}"),
        json={
            "revision": started.json()["revision"],
            "item": {"exercise_id": entry["exercise"]["id"], "sets": 6, "reps_min": 3},
        },
        headers=h,
    )
    published = await client.post(
        url(owner, f"/workout-plans/{plan['id']}/publish"),
        json={"revision": edited.json()["revision"]},
        headers=h,
    )
    assert published.json()["current_version"] == 2

    detail = (
        await client.get(url(owner, f"/workout-assignments/{created['id']}"), headers=h)
    ).json()
    assert detail["plan"]["version"] == 1 and detail["plan"]["latest_version"] == 2
    assert detail["plan"]["newer_version_available"] is True
    assert detail["plan_version"]["content"] == v1_content
    stored = await db_scalar(
        "SELECT v.version FROM workout_assignments a JOIN workout_plan_versions v "
        "ON v.id = a.plan_version_id WHERE a.id = :id",
        id=created["id"],
    )
    assert stored == 1

    # Members see exactly the assigned version too.
    me = await member_login(client, owner, m)
    mine = (
        await client.get(
            url(owner, f"/me/workout-assignments/{created['id']}"), headers=bearer(me.token)
        )
    ).json()
    assert (
        mine["version"] == 1 and mine["plan_version"]["content"]["days"][0]["items"][0]["sets"] == 3
    )

    # A new assignment defaults to the latest version; an older published one can be chosen.
    await act(client, owner, created["id"], "end", {"reason": "Moving to v2"})
    latest = (await assign(client, owner, member_id=m["id"], plan_id=plan["id"])).json()
    assert latest["plan"]["version"] == 2
    await act(client, owner, latest["id"], "end", {"reason": "Back to v1"})
    older = (await assign(client, owner, member_id=m["id"], plan_id=plan["id"], version=1)).json()
    assert older["plan"]["version"] == 1


async def test_pause_resume_end_and_history(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    manager = await add_staff(client, owner, role="manager")
    m = await member(client, owner)
    plan = await published_plan(client, owner)
    aid = (await assign(client, owner, member_id=m["id"], plan_id=plan["id"])).json()["id"]

    assert (await act(client, owner, aid, "pause", {})).status_code == 422
    assert (
        await act(client, owner, aid, "pause", {"reason": "ok"})
    ).status_code == 422  # too short
    paused = await act(client, owner, aid, "pause", {"reason": "Travelling for two weeks"})
    assert paused.status_code == 200 and paused.json()["status"] == "paused"
    assert paused.json()["status_reason"] == "Travelling for two weeks"
    again = await act(client, owner, aid, "pause", {"reason": "Again please"})
    assert again.status_code == 409 and error_code(again) == "invalid_assignment_transition"
    resumed = await act(client, manager, aid, "resume", {})
    assert resumed.json()["status"] == "active" and resumed.json()["status_reason"] is None
    assert (await act(client, owner, aid, "end", {})).status_code == 422
    ended = await act(client, owner, aid, "end", {"reason": "Goal reached"})
    assert ended.json()["status"] == "ended" and ended.json()["status_reason"] == "Goal reached"
    for action in ("resume", "pause", "end"):
        resp = await act(client, owner, aid, action, {"reason": "Not allowed"})
        assert resp.status_code == 409, action

    history = ended.json()["history"]
    assert [e["action"] for e in history] == ["ended", "resumed", "paused", "assigned"]
    assert history[1]["actor_name"] == "Manager Person" and history[0]["reason"] == "Goal reached"
    assert all(e["occurred_at"] for e in history)
    listed = (
        await client.get(
            url(owner, "/workout-assignments"),
            params={"status": "ended"},
            headers=bearer(owner.token),
        )
    ).json()
    assert listed["total"] == 1
    assert (
        await db_scalar(
            "SELECT count(*) FROM audit_logs WHERE target_id = :id AND action LIKE 'workout.%'",
            id=aid,
        )
        == 4
    )
    # A new assignment is possible once the previous one ended.
    assert (await assign(client, owner, member_id=m["id"], plan_id=plan["id"])).status_code == 201


async def test_roles_member_self_service_and_isolation(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    rival = await create_owner(client, "bravo")
    desk = await add_staff(client, owner, role="receptionist")
    trainer_a, token_a = await trainer_login(client, owner)
    trainer_b, token_b = await trainer_login(client, owner)
    ta, tb = as_member(token_a, owner.gym_id), as_member(token_b, owner.gym_id)
    asha, bina = await member(client, owner, "Asha"), await member(client, owner, "Bina")
    plan = await published_plan(client, owner)
    await link(client, owner, trainer_a["id"], asha["id"])

    # Trainer A assigns to a linked member (as themself); not to unlinked members or as others.
    mine = await assign(client, ta, member_id=asha["id"], plan_id=plan["id"], kind="personal")
    assert mine.status_code == 201 and mine.json()["trainer"]["id"] == trainer_a["id"]
    aid = mine.json()["id"]
    assert (await assign(client, ta, member_id=bina["id"], plan_id=plan["id"])).status_code == 403
    as_other = await assign(
        client, tb, member_id=asha["id"], plan_id=plan["id"], trainer_id=trainer_a["id"]
    )
    assert as_other.status_code == 403

    # Trainer B: invisible until linked, then visible but not manageable.
    assert (
        await client.get(url(tb, f"/workout-assignments/{aid}"), headers=bearer(token_b))
    ).status_code == 404
    assert (await client.get(url(tb, "/workout-assignments"), headers=bearer(token_b))).json()[
        "total"
    ] == 0
    await link(client, owner, trainer_b["id"], asha["id"])
    seen = await client.get(url(tb, f"/workout-assignments/{aid}"), headers=bearer(token_b))
    assert seen.status_code == 200 and seen.json()["can_manage"] is False
    assert (await act(client, tb, aid, "pause", {"reason": "Not mine"})).status_code == 403
    assert (await act(client, ta, aid, "pause", {"reason": "Injury break"})).status_code == 200

    # Receptionists have no access.
    assert (
        await client.get(url(desk, "/workout-assignments"), headers=bearer(desk.token))
    ).status_code == 403
    assert (await assign(client, desk, member_id=bina["id"], plan_id=plan["id"])).status_code == 403

    # Members: only their own, without staff-written reasons; no staff endpoints.
    asha_login = await member_login(client, owner, asha)
    bina_login = await member_login(client, owner, bina)
    own = (
        await client.get(url(owner, "/me/workout-assignments"), headers=bearer(asha_login.token))
    ).json()
    assert own["total"] == 1 and own["items"][0]["status"] == "paused"
    assert (
        "status_reason" not in own["items"][0]
        and own["items"][0]["trainer_name"] == trainer_a["full_name"]
    )
    other = await client.get(
        url(owner, f"/me/workout-assignments/{aid}"), headers=bearer(bina_login.token)
    )
    assert other.status_code == 404
    assert (
        await client.get(url(owner, "/me/workout-assignments"), headers=bearer(bina_login.token))
    ).json()["total"] == 0
    assert (
        await client.get(url(owner, "/workout-assignments"), headers=bearer(asha_login.token))
    ).status_code == 403
    assert (
        await client.get(url(owner, "/me/workout-assignments"), headers=bearer(owner.token))
    ).status_code == 403

    # Other gyms see nothing.
    assert (
        await client.get(url(owner, f"/workout-assignments/{aid}"), headers=bearer(rival.token))
    ).status_code == 404
    cross = await client.get(url(rival, f"/workout-assignments/{aid}"), headers=bearer(rival.token))
    assert cross.status_code == 404 and error_code(cross) == "assignment_not_found"
    assert (await act(client, rival, aid, "end", {"reason": "Hostile"})).status_code == 404
    assert (
        await client.get(url(rival, "/workout-assignments"), headers=bearer(rival.token))
    ).json()["total"] == 0


async def test_concurrent_creates_and_status_changes(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    m = await member(client, owner)
    plan = await published_plan(client, owner)
    creates = await asyncio.gather(
        *(assign(client, owner, member_id=m["id"], plan_id=plan["id"]) for _ in range(3))
    )
    assert sorted(r.status_code for r in creates) == [201, 409, 409]
    aid = next(r for r in creates if r.status_code == 201).json()["id"]
    assert (
        await db_scalar("SELECT count(*) FROM workout_assignments WHERE member_id = :m", m=m["id"])
        == 1
    )

    ends = await asyncio.gather(
        act(client, owner, aid, "end", {"reason": "Finished early"}),
        act(client, owner, aid, "end", {"reason": "Finished early"}),
    )
    assert sorted(r.status_code for r in ends) == [200, 409]
    assert (
        await db_scalar(
            "SELECT count(*) FROM workout_assignment_events "
            "WHERE assignment_id = :a AND action = 'ended'",
            a=aid,
        )
        == 1
    )
