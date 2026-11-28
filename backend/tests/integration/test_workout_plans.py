"""Workout plan builder (Milestone 5, stage 4): drafts, granular edits, publishing, version
immutability, history, duplication, archiving, exercise rules, RBAC and concurrency."""

from __future__ import annotations

import asyncio
from typing import Any

from httpx import AsyncClient, Response
from sqlalchemy import text

from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    app_role_engine,
    bearer,
    create_owner,
    db_scalar,
    error_code,
)
from tests.integration.test_trainers import trainer_login


def url(actor: Member, path: str = "") -> str:
    return f"{API}/gyms/{actor.gym_id}/workout-plans{path}"


async def exercise_id(client: AsyncClient, actor: Member, name: str) -> str:
    resp = await client.get(
        f"{API}/gyms/{actor.gym_id}/exercises", params={"q": name}, headers=bearer(actor.token)
    )
    match = [e for e in resp.json()["items"] if e["name"] == name]
    assert match, name
    return str(match[0]["id"])


def item(ex: str, **extra: Any) -> dict[str, Any]:
    return {
        "exercise_id": ex,
        "sets": 3,
        "reps_min": 8,
        "reps_max": 12,
        "rest_seconds": 90,
        **extra,
    }


async def content(client: AsyncClient, actor: Member, **extra: Any) -> dict[str, Any]:
    squat = await exercise_id(client, actor, "Barbell Back Squat")
    bench = await exercise_id(client, actor, "Barbell Bench Press")
    plank = await exercise_id(client, actor, "Plank")
    body: dict[str, Any] = {
        "name": "Strength Foundations",
        "description": "Three full-body sessions a week.",
        "goal": "strength",
        "difficulty": "beginner",
        "duration_weeks": 8,
        "days_per_week": 2,
        "trainer_notes": "Focus on form.",
        "days": [
            {"title": "Lower body", "items": [item(squat, load_kg="60.5")]},
            {"title": "Recovery", "is_rest_day": True, "notes": "Walk 20 minutes."},
            {
                "title": "Upper body",
                "items": [item(bench), {"exercise_id": plank, "sets": 3, "duration_seconds": 45}],
            },
        ],
    }
    body.update(extra)
    return body


async def create_plan(client: AsyncClient, actor: Member, **extra: Any) -> dict[str, Any]:
    resp = await client.post(
        url(actor), json=await content(client, actor, **extra), headers=bearer(actor.token)
    )
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


async def call(
    client: AsyncClient, actor: Member, method: str, path: str, body: Any = None, **params: Any
) -> Response:
    return await client.request(
        method, url(actor, path), json=body, params=params or None, headers=bearer(actor.token)
    )


# --- Creation & validation --------------------------------------------------------------------


async def test_create_plan_and_validation(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    plan = await create_plan(client, owner)
    assert (plan["status"], plan["current_version"], plan["has_draft"], plan["revision"]) == (
        "draft",
        0,
        True,
        0,
    )
    draft = plan["draft"]
    assert [d["day_number"] for d in draft["days"]] == [1, 2, 3]
    assert draft["days"][1]["is_rest_day"] is True and draft["days"][1]["items"] == []
    assert draft["days"][0]["items"][0]["load_kg"] == "60.50"
    assert draft["days"][0]["items"][0]["exercise"]["name"] == "Barbell Back Squat"
    assert draft["disclaimer"] is None and plan["publish_issues"] == []

    rehab = await create_plan(client, owner, goal="rehabilitation_support", name="Knee Support")
    assert "not medical treatment" in rehab["draft"]["disclaimer"]

    base = await content(client, owner)
    ex = base["days"][0]["items"][0]["exercise_id"]
    bad_variants: list[dict[str, Any]] = [
        {"days": [{"title": "A", "items": [{"exercise_id": ex, "sets": 3}]}]},  # no reps/duration
        {"days": [{"title": "A", "items": [item(ex, reps_min=12, reps_max=8)]}]},
        {
            "days": [
                {"title": "A", "items": [item(ex, reps_min=None, reps_max=10, duration_seconds=30)]}
            ]
        },
        {"days": [{"title": "R", "is_rest_day": True, "items": [item(ex)]}]},
        {"days": [{"title": f"D{i}"} for i in range(8)]},
        {"days": [{"title": "A", "items": [item(ex, load_kg="1000.01")]}]},
        {"days": [{"title": "A", "items": [item(ex, sets=0)]}]},
        {"days": [{"title": "A", "items": [item(ex, rest_seconds=901)]}]},
        {"duration_weeks": 0},
        {"goal": "diagnosis"},
        {"days_per_week": 8},
        {"gym_id": owner.gym_id},
    ]
    for variant in bad_variants:
        resp = await call(client, owner, "POST", "", {**base, **variant})
        assert resp.status_code == 422, variant


# --- Draft editing ------------------------------------------------------------------------------


async def test_granular_draft_editing_ordering_and_revisions(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    plan = await create_plan(client, owner)
    pid, rev = plan["id"], plan["revision"]
    days = plan["draft"]["days"]
    lower, rest, upper = (d["key"] for d in days)
    curl = await exercise_id(client, owner, "Hammer Curl")

    added = await call(
        client,
        owner,
        "POST",
        f"/{pid}/draft/days/{upper}/exercises",
        {"revision": rev, "item": item(curl), "position": 1},
    )
    assert added.status_code == 200, added.text
    upper_items = added.json()["draft"]["days"][2]["items"]
    assert [i["exercise"]["name"] for i in upper_items] == [
        "Hammer Curl",
        "Barbell Bench Press",
        "Plank",
    ]
    rev = added.json()["revision"]
    assert rev == 1

    stale = await call(
        client,
        owner,
        "POST",
        f"/{pid}/draft/days/{upper}/exercises",
        {"revision": 0, "item": item(curl)},
    )
    assert stale.status_code == 409 and error_code(stale) == "plan_revision_conflict"

    curl_key = upper_items[0]["key"]
    moved = await call(
        client,
        owner,
        "POST",
        f"/{pid}/draft/exercises/{curl_key}/move",
        {"revision": rev, "to_day_key": lower},
    )
    assert moved.status_code == 200
    rev = moved.json()["revision"]
    lower_names = [i["exercise"]["name"] for i in moved.json()["draft"]["days"][0]["items"]]
    assert lower_names == ["Barbell Back Squat", "Hammer Curl"]
    to_rest = await call(
        client,
        owner,
        "POST",
        f"/{pid}/draft/exercises/{curl_key}/move",
        {"revision": rev, "to_day_key": rest},
    )
    assert to_rest.status_code == 422 and error_code(to_rest) == "rest_day_has_no_exercises"

    updated = await call(
        client,
        owner,
        "PATCH",
        f"/{pid}/draft/exercises/{curl_key}",
        {"revision": rev, "item": item(curl, sets=5, notes="Slow negatives")},
    )
    assert updated.status_code == 200
    rev = updated.json()["revision"]
    entry = updated.json()["draft"]["days"][0]["items"][1]
    assert (entry["key"], entry["sets"], entry["notes"]) == (curl_key, 5, "Slow negatives")

    reordered = await call(
        client,
        owner,
        "PUT",
        f"/{pid}/draft/days/order",
        {"revision": rev, "day_keys": [upper, rest, lower]},
    )
    assert reordered.status_code == 200
    rev = reordered.json()["revision"]
    assert [d["title"] for d in reordered.json()["draft"]["days"]] == [
        "Upper body",
        "Recovery",
        "Lower body",
    ]
    assert [d["day_number"] for d in reordered.json()["draft"]["days"]] == [1, 2, 3]
    bad_order = await call(
        client,
        owner,
        "PUT",
        f"/{pid}/draft/days/order",
        {"revision": rev, "day_keys": [upper, lower]},
    )
    assert bad_order.status_code == 422 and error_code(bad_order) == "invalid_day_order"

    removed = await call(
        client, owner, "DELETE", f"/{pid}/draft/exercises/{curl_key}", revision=rev
    )
    assert removed.status_code == 200
    rev = removed.json()["revision"]
    new_day = await call(
        client,
        owner,
        "POST",
        f"/{pid}/draft/days",
        {"revision": rev, "day": {"title": "Conditioning", "is_rest_day": True}, "position": 2},
    )
    assert new_day.status_code == 200
    rev = new_day.json()["revision"]
    titles = [d["title"] for d in new_day.json()["draft"]["days"]]
    assert titles == ["Upper body", "Conditioning", "Recovery", "Lower body"]
    gone = await call(client, owner, "DELETE", f"/{pid}/draft/days/{rest}", revision=rev)
    assert gone.status_code == 200 and len(gone.json()["draft"]["days"]) == 3
    missing = await call(
        client, owner, "DELETE", f"/{pid}/draft/days/{rest}", revision=gone.json()["revision"]
    )
    assert missing.status_code == 404 and error_code(missing) == "plan_day_not_found"


# --- Publishing & versions ---------------------------------------------------------------------


async def test_publish_versions_are_immutable_and_history_is_kept(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    plan = await create_plan(client, owner, days_per_week=3)
    pid = plan["id"]
    not_ready = await call(client, owner, "POST", f"/{pid}/publish", {"revision": plan["revision"]})
    assert not_ready.status_code == 422 and error_code(not_ready) == "plan_not_ready"

    body = await content(client, owner)
    saved = await call(client, owner, "PUT", f"/{pid}/draft", {"revision": 0, "content": body})
    assert saved.status_code == 200 and saved.json()["publish_issues"] == []
    published = await call(
        client, owner, "POST", f"/{pid}/publish", {"revision": saved.json()["revision"]}
    )
    assert published.status_code == 200, published.text
    v1 = published.json()
    assert (v1["status"], v1["current_version"], v1["has_draft"], v1["draft"]) == (
        "published",
        1,
        False,
        None,
    )
    v1_content = v1["published"]["content"]
    assert v1_content["days"][0]["items"][0]["sets"] == 3

    # A published plan cannot be edited in place.
    in_place = await call(
        client, owner, "PUT", f"/{pid}/draft", {"revision": v1["revision"], "content": body}
    )
    assert in_place.status_code == 409 and error_code(in_place) == "no_draft"

    started = await call(client, owner, "POST", f"/{pid}/new-version", {"revision": v1["revision"]})
    assert started.status_code == 200 and started.json()["has_draft"] is True
    again = await call(
        client, owner, "POST", f"/{pid}/new-version", {"revision": started.json()["revision"]}
    )
    assert again.status_code == 409 and error_code(again) == "draft_exists"
    edited = started.json()["draft"]
    edited_body = {
        k: edited[k]
        for k in (
            "name",
            "description",
            "goal",
            "difficulty",
            "duration_weeks",
            "days_per_week",
            "trainer_notes",
        )
    }
    edited_body["name"] = "Strength Foundations II"
    edited_body["days"] = [
        {
            "key": d["key"],
            "title": d["title"],
            "notes": d["notes"],
            "is_rest_day": d["is_rest_day"],
            "items": [
                {
                    "key": i["key"],
                    "exercise_id": i["exercise"]["id"],
                    "sets": 5,
                    "reps_min": i["reps_min"],
                    "reps_max": i["reps_max"],
                    "load_kg": i["load_kg"],
                    "rest_seconds": i["rest_seconds"],
                    "duration_seconds": i["duration_seconds"],
                    "notes": i["notes"],
                }
                for i in d["items"]
            ],
        }
        for d in edited["days"]
    ]
    saved2 = await call(
        client,
        owner,
        "PUT",
        f"/{pid}/draft",
        {"revision": started.json()["revision"], "content": edited_body},
    )
    assert saved2.status_code == 200, saved2.text
    # Until published, the plan still shows version 1 to everyone.
    assert saved2.json()["published"]["content"] == v1_content
    assert saved2.json()["name"] == "Strength Foundations"
    v2 = await call(
        client, owner, "POST", f"/{pid}/publish", {"revision": saved2.json()["revision"]}
    )
    assert v2.status_code == 200 and v2.json()["current_version"] == 2
    assert v2.json()["name"] == "Strength Foundations II"

    history = (await call(client, owner, "GET", f"/{pid}/versions")).json()
    assert [h["version"] for h in history] == [2, 1]
    old = (await call(client, owner, "GET", f"/{pid}/versions/1")).json()
    assert old["content"] == v1_content and old["name"] == "Strength Foundations"
    new = (await call(client, owner, "GET", f"/{pid}/versions/2")).json()
    assert new["content"]["days"][0]["items"][0]["sets"] == 5
    assert (await call(client, owner, "GET", f"/{pid}/versions/3")).status_code == 404

    # The database refuses changes to published rows even for direct runtime-role SQL.
    engine = app_role_engine()
    async with engine.begin() as conn:
        await conn.execute(
            text("SELECT set_config('app.current_gym_id', :g, true)"), {"g": owner.gym_id}
        )
        for sql in (
            "UPDATE workout_plan_items SET sets = 1",
            "UPDATE workout_plan_versions SET name = 'x'",
            "DELETE FROM workout_plan_days",
        ):
            assert (await conn.execute(text(sql))).rowcount == 0, sql
    await engine.dispose()
    assert (
        await db_scalar("SELECT count(*) FROM workout_plan_versions WHERE plan_id = :p", p=pid) == 2
    )

    # Discarding a pending draft keeps the published version.
    started3 = await call(
        client, owner, "POST", f"/{pid}/new-version", {"revision": v2.json()["revision"]}
    )
    discarded = await call(
        client, owner, "DELETE", f"/{pid}/draft", revision=started3.json()["revision"]
    )
    assert discarded.status_code == 200 and discarded.json()["has_draft"] is False
    assert discarded.json()["current_version"] == 2


async def test_duplicate_archive_restore_and_listing(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    plan = await create_plan(client, owner)
    published = await call(client, owner, "POST", f"/{plan['id']}/publish", {"revision": 0})
    assert published.status_code == 200

    copy = await call(client, owner, "POST", f"/{plan['id']}/duplicate", {})
    assert copy.status_code == 201
    dup = copy.json()
    assert (dup["name"], dup["status"], dup["current_version"]) == (
        "Copy of Strength Foundations",
        "draft",
        0,
    )
    assert len(dup["draft"]["days"]) == 3
    assert (
        dup["draft"]["days"][0]["key"] != published.json()["published"]["content"]["days"][0]["key"]
    )
    named = await call(client, owner, "POST", f"/{plan['id']}/duplicate", {"name": "Summer Block"})
    assert named.json()["name"] == "Summer Block"

    archived = await call(client, owner, "POST", f"/{plan['id']}/archive")
    assert archived.status_code == 200 and archived.json()["status"] == "archived"
    blocked = await call(
        client,
        owner,
        "POST",
        f"/{plan['id']}/new-version",
        {"revision": archived.json()["revision"]},
    )
    assert blocked.status_code == 409 and error_code(blocked) == "plan_archived"
    listing = (await call(client, owner, "GET", "")).json()
    assert plan["id"] not in [p["id"] for p in listing["items"]] and listing["total"] == 2
    with_archived = (await call(client, owner, "GET", "", include_archived="true")).json()
    assert with_archived["total"] == 3
    restored = await call(client, owner, "POST", f"/{plan['id']}/restore")
    assert restored.json()["status"] == "published"

    drafts = (await call(client, owner, "GET", "", status="draft", sort="name")).json()
    assert [p["name"] for p in drafts["items"]] == ["Copy of Strength Foundations", "Summer Block"]
    found = (await call(client, owner, "GET", "", q="summer")).json()
    assert found["total"] == 1
    paged = (await call(client, owner, "GET", "", limit=1, offset=1, sort="name")).json()
    assert paged["total"] == 3 and len(paged["items"]) == 1
    actions = await db_scalar(
        "SELECT array_agg(DISTINCT action) FROM audit_logs WHERE target_type = 'workout_plan'"
    )
    assert {
        "workout_plan.created",
        "workout_plan.published",
        "workout_plan.duplicated",
        "workout_plan.status_changed",
    } <= set(actions)


# --- Exercise rules -----------------------------------------------------------------------------


async def test_exercise_selection_archived_and_cross_gym_rules(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    rival = await create_owner(client, "bravo")
    h = bearer(owner.token)
    ex_url = f"{API}/gyms/{owner.gym_id}/exercises"
    own = await client.post(
        ex_url,
        json={
            "name": "Sled Push",
            "category": "legs",
            "exercise_type": "strength",
            "difficulty": "intermediate",
        },
        headers=h,
    )
    foreign = await client.post(
        f"{API}/gyms/{rival.gym_id}/exercises",
        json={
            "name": "Rival Move",
            "category": "legs",
            "exercise_type": "strength",
            "difficulty": "beginner",
        },
        headers=bearer(rival.token),
    )
    sled, rival_ex = own.json()["id"], foreign.json()["id"]

    base = await content(client, owner)
    base["days"][0]["items"].append(item(rival_ex))
    cross = await call(client, owner, "POST", "", base)
    assert cross.status_code == 422 and error_code(cross) == "exercise_not_found"

    base = await content(client, owner)
    base["days"][0]["items"].append(item(sled))
    plan = (await call(client, owner, "POST", "", base)).json()
    await call(client, owner, "POST", f"/{plan['id']}/publish", {"revision": 0})
    await client.post(f"{ex_url}/{sled}/archive", headers=h)

    # New selections refuse the archived exercise...
    fresh = await content(client, owner)
    fresh["days"][0]["items"].append(item(sled))
    refused = await call(client, owner, "POST", "", fresh)
    assert refused.status_code == 422 and error_code(refused) == "exercise_archived"
    # ...but the plan that already uses it keeps working through new versions.
    detail = (await call(client, owner, "GET", f"/{plan['id']}")).json()
    started = await call(
        client, owner, "POST", f"/{plan['id']}/new-version", {"revision": detail["revision"]}
    )
    lower = started.json()["draft"]["days"][0]
    sled_entry = next(i for i in lower["items"] if i["exercise"]["id"] == sled)
    assert sled_entry["exercise"]["is_active"] is False
    edited = await call(
        client,
        owner,
        "PATCH",
        f"/{plan['id']}/draft/exercises/{sled_entry['key']}",
        {"revision": started.json()["revision"], "item": item(sled, sets=2)},
    )
    assert edited.status_code == 200, edited.text
    republished = await call(
        client, owner, "POST", f"/{plan['id']}/publish", {"revision": edited.json()["revision"]}
    )
    assert republished.status_code == 200
    # Adding a different archived exercise to that plan is still refused.
    other = await client.post(
        ex_url,
        json={
            "name": "Tyre Flip",
            "category": "full_body",
            "exercise_type": "strength",
            "difficulty": "advanced",
        },
        headers=h,
    )
    await client.post(f"{ex_url}/{other.json()['id']}/archive", headers=h)
    again = await call(
        client,
        owner,
        "POST",
        f"/{plan['id']}/new-version",
        {"revision": republished.json()["revision"]},
    )
    day_key = again.json()["draft"]["days"][0]["key"]
    refused_here = await call(
        client,
        owner,
        "POST",
        f"/{plan['id']}/draft/days/{day_key}/exercises",
        {"revision": again.json()["revision"], "item": item(other.json()["id"])},
    )
    assert refused_here.status_code == 422 and error_code(refused_here) == "exercise_archived"


# --- RBAC & isolation ---------------------------------------------------------------------------


async def test_role_permissions_ownership_and_isolation(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    rival = await create_owner(client, "bravo")
    manager = await add_staff(client, owner, role="manager")
    desk = await add_staff(client, owner, role="receptionist")
    bare_trainer = await add_staff(client, owner, role="trainer", label="bare")
    _, token_a = await trainer_login(client, owner)
    _, token_b = await trainer_login(client, owner)
    trainer_a = Member(
        email="",
        user_id="",
        token=token_a,
        refresh_token=None,
        gym_id=owner.gym_id,
        membership_id="",
        role="trainer",
    )
    trainer_b = Member(
        email="",
        user_id="",
        token=token_b,
        refresh_token=None,
        gym_id=owner.gym_id,
        membership_id="",
        role="trainer",
    )

    plan = await create_plan(client, trainer_a)
    assert plan["owner_trainer"] is not None and plan["can_edit"] is True
    pid = plan["id"]

    # Another trainer can read and duplicate, not edit.
    seen = await call(client, trainer_b, "GET", f"/{pid}")
    assert seen.status_code == 200 and seen.json()["can_edit"] is False
    denied = await call(
        client,
        trainer_b,
        "PUT",
        f"/{pid}/draft",
        {"revision": 0, "content": await content(client, trainer_b)},
    )
    assert denied.status_code == 403
    assert (await call(client, trainer_b, "POST", f"/{pid}/archive")).status_code == 403
    copy = await call(client, trainer_b, "POST", f"/{pid}/duplicate", {})
    assert copy.status_code == 201 and copy.json()["can_edit"] is True

    # Managers edit any plan; a trainer without a profile cannot create plans.
    by_manager = await call(client, manager, "POST", f"/{pid}/publish", {"revision": 0})
    assert by_manager.status_code == 200
    no_profile = await call(client, bare_trainer, "POST", "", await content(client, owner))
    assert no_profile.status_code == 403 and error_code(no_profile) == "trainer_profile_required"
    for resp in (
        await call(client, desk, "GET", ""),
        await call(client, desk, "GET", f"/{pid}"),
        await call(client, desk, "POST", "", await content(client, owner)),
    ):
        assert resp.status_code == 403

    # Other gyms: their URL is refused, and ids from this gym do not resolve in theirs.
    assert (await client.get(url(owner, f"/{pid}"), headers=bearer(rival.token))).status_code == 404
    other = await call(client, rival, "GET", f"/{pid}")
    assert other.status_code == 404 and error_code(other) == "workout_plan_not_found"
    assert (await call(client, rival, "POST", f"/{pid}/duplicate", {})).status_code == 404
    assert (await call(client, rival, "GET", "")).json()["total"] == 0


# --- Concurrency --------------------------------------------------------------------------------


async def test_concurrent_saves_and_publishes(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    plan = await create_plan(client, owner)
    pid = plan["id"]
    body_a = await content(client, owner, name="Version A")
    body_b = await content(client, owner, name="Version B")
    results = await asyncio.gather(
        call(client, owner, "PUT", f"/{pid}/draft", {"revision": 0, "content": body_a}),
        call(client, owner, "PUT", f"/{pid}/draft", {"revision": 0, "content": body_b}),
    )
    codes = sorted(r.status_code for r in results)
    assert codes == [200, 409], [r.text for r in results]
    winner = next(r for r in results if r.status_code == 200).json()
    assert winner["revision"] == 1

    publishes = await asyncio.gather(
        call(client, owner, "POST", f"/{pid}/publish", {"revision": 1}),
        call(client, owner, "POST", f"/{pid}/publish", {"revision": 1}),
    )
    assert sorted(r.status_code for r in publishes) == [200, 409]
    assert (
        await db_scalar("SELECT count(*) FROM workout_plan_versions WHERE plan_id = :p", p=pid) == 1
    )
