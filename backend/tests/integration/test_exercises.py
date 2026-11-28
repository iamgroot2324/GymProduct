"""Exercise library (Milestone 5, stage 3): system visibility and immutability, gym exercise
lifecycle, cross-gym isolation, RBAC, search/filter/pagination, validation, media URLs and
seed idempotency."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import _EXERCISE_TABLE, _SYSTEM_EXERCISES
from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    bearer,
    create_owner,
    db_execute,
    db_scalar,
    error_code,
    owner_engine,
)

SYSTEM_COUNT = len(_SYSTEM_EXERCISES)


def url(actor: Member, path: str = "") -> str:
    return f"{API}/gyms/{actor.gym_id}/exercises{path}"


def payload(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": "Sled Push",
        "category": "legs",
        "exercise_type": "strength",
        "difficulty": "intermediate",
        "description": "Drive the sled across the turf.",
        "target_muscles": ["Quadriceps", "glutes", "quadriceps"],
        "equipment": ["Sled", "turf  lane"],
        "instructions": ["Lean in", "Drive with short steps"],
        "default_sets": 4,
        "default_reps": "20-30",
        "default_rest_seconds": 90,
        "media_url": "https://videos.example.com/sled-push.mp4",
    }
    body.update(overrides)
    return body


async def create(client: AsyncClient, actor: Member, **overrides: Any) -> dict[str, Any]:
    resp = await client.post(url(actor), json=payload(**overrides), headers=bearer(actor.token))
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


async def test_system_exercises_are_visible_and_read_only(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    h = bearer(owner.token)
    listing = (await client.get(url(owner, "?limit=100"), headers=h)).json()
    assert listing["total"] == SYSTEM_COUNT == 48
    first = listing["items"][0]
    assert first["source"] == "system" and first["editable"] is False
    assert first["instructions"] and first["category"]

    detail = await client.get(url(owner, f"/{first['id']}"), headers=h)
    assert detail.status_code == 200 and detail.json()["name"] == first["name"]
    for method, path, body in (
        ("PATCH", f"/{first['id']}", {"name": "Renamed"}),
        ("POST", f"/{first['id']}/archive", None),
        ("POST", f"/{first['id']}/restore", None),
    ):
        resp = await client.request(method, url(owner, path), json=body, headers=h)
        assert resp.status_code == 403 and error_code(resp) == "system_exercise_read_only"
    # No delete endpoint exists at all.
    assert (await client.delete(url(owner, f"/{first['id']}"), headers=h)).status_code == 405
    unchanged = await db_scalar("SELECT name FROM exercises WHERE id = :id", id=first["id"])
    assert unchanged == first["name"]


async def test_seed_is_idempotent_and_duplicates_are_rejected() -> None:
    engine = owner_engine()
    async with engine.begin() as conn:
        await conn.execute(
            pg_insert(_EXERCISE_TABLE).values(_SYSTEM_EXERCISES).on_conflict_do_nothing()
        )
    await engine.dispose()
    assert await db_scalar("SELECT count(*) FROM exercises WHERE gym_id IS NULL") == SYSTEM_COUNT
    with pytest.raises(IntegrityError, match="uq_exercises_system_name_key"):
        await db_execute(
            "INSERT INTO exercises (id, gym_id, name, name_key, category, exercise_type, "
            "difficulty) VALUES (gen_random_uuid(), NULL, 'Push-Up', 'push-up', 'chest', "
            "'strength', 'beginner')"
        )


async def test_gym_exercise_create_edit_archive_restore(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    h = bearer(owner.token)
    created = await create(client, owner)
    assert created["source"] == "gym" and created["editable"] is True
    assert created["target_muscles"] == ["quadriceps", "glutes"]
    assert created["equipment"] == ["sled", "turf lane"]

    dup = await client.post(url(owner), json=payload(name="  sled   PUSH "), headers=h)
    assert dup.status_code == 409 and error_code(dup) == "exercise_name_taken"
    clash = await client.post(url(owner), json=payload(name="push-up"), headers=h)
    assert clash.status_code == 409 and error_code(clash) == "exercise_name_taken"

    patched = await client.patch(
        url(owner, f"/{created['id']}"),
        json={"name": "Heavy Sled Push", "media_url": None, "equipment": None, "difficulty": None},
        headers=h,
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert (body["name"], body["media_url"], body["equipment"], body["difficulty"]) == (
        "Heavy Sled Push",
        None,
        [],
        "intermediate",
    )

    archived = await client.post(url(owner, f"/{created['id']}/archive"), headers=h)
    assert archived.status_code == 200 and archived.json()["is_active"] is False
    again = await client.post(url(owner, f"/{created['id']}/archive"), headers=h)
    assert again.status_code == 409
    default = (await client.get(url(owner, "?source=gym"), headers=h)).json()
    assert default["total"] == 0
    with_archived = (
        await client.get(url(owner, "?source=gym&include_archived=true"), headers=h)
    ).json()
    assert with_archived["total"] == 1
    # An archived exercise stays readable by id (plans keep referencing it) and can be restored.
    assert (await client.get(url(owner, f"/{created['id']}"), headers=h)).status_code == 200
    restored = await client.post(url(owner, f"/{created['id']}/restore"), headers=h)
    assert restored.status_code == 200 and restored.json()["is_active"] is True

    actions = await db_scalar(
        "SELECT array_agg(action ORDER BY occurred_at) FROM audit_logs WHERE target_id = :id",
        id=created["id"],
    )
    assert actions == [
        "exercise.created",
        "exercise.updated",
        "exercise.archived",
        "exercise.restored",
    ]


async def test_cross_gym_isolation(client: AsyncClient) -> None:
    alpha = await create_owner(client, "alpha")
    bravo = await create_owner(client, "bravo")
    mine = await create(client, alpha)
    hb = bearer(bravo.token)
    assert (await client.get(url(bravo, "?source=gym"), headers=hb)).json()["total"] == 0
    assert (await client.get(url(bravo, "?limit=100"), headers=hb)).json()["total"] == SYSTEM_COUNT
    for method, path, body in (
        ("GET", f"/{mine['id']}", None),
        ("PATCH", f"/{mine['id']}", {"name": "Stolen"}),
        ("POST", f"/{mine['id']}/archive", None),
    ):
        resp = await client.request(method, url(bravo, path), json=body, headers=hb)
        assert resp.status_code == 404 and error_code(resp) == "exercise_not_found", path
    # Using the other gym's URL is refused before anything else.
    foreign = await client.get(url(alpha, f"/{mine['id']}"), headers=hb)
    assert foreign.status_code == 404 and error_code(foreign) == "gym_not_found"
    # Bravo may create an exercise with the same name in its own library.
    await create(client, bravo)
    facets = (await client.get(url(bravo, "/facets"), headers=hb)).json()
    assert "sled" in facets["equipment"]


async def test_role_permissions(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    trainer = await add_staff(client, owner, role="trainer")
    manager = await add_staff(client, owner, role="manager")
    desk = await add_staff(client, owner, role="receptionist")
    created = await create(client, trainer)  # trainers build the gym's library
    assert created["editable"] is True
    await create(
        client, manager, name="Battle Rope Waves", category="cardio", exercise_type="cardio"
    )
    assert (await client.get(url(desk), headers=bearer(desk.token))).status_code == 403
    denied = await client.post(
        url(desk), json=payload(name="Desk Move"), headers=bearer(desk.token)
    )
    assert denied.status_code == 403


async def test_search_filter_sort_paginate_and_facets(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    h = bearer(owner.token)
    await create(client, owner)

    def names(resp: Any) -> list[str]:
        return [e["name"] for e in resp.json()["items"]]

    chest = await client.get(url(owner, "?category=chest&limit=100"), headers=h)
    assert chest.json()["total"] == 5 and all(
        e["category"] == "chest" for e in chest.json()["items"]
    )
    assert "Barbell Bench Press" in names(await client.get(url(owner, "?q=bench"), headers=h))
    by_muscle = await client.get(url(owner, "?q=hamstrings&limit=100"), headers=h)
    assert {"Romanian Deadlift", "Leg Curl"} <= set(names(by_muscle))
    sled = await client.get(url(owner, "?equipment=Sled"), headers=h)
    assert names(sled) == ["Sled Push"]
    advanced = await client.get(url(owner, "?difficulty=advanced&limit=100"), headers=h)
    assert names(advanced) == ["Deadlift"]
    cardio = await client.get(
        url(owner, "?exercise_type=cardio&category=cardio&limit=100"), headers=h
    )
    assert cardio.json()["total"] == 5
    escaped = await client.get(url(owner, "?q=%25"), headers=h)
    assert escaped.json()["total"] == 0

    page1 = (await client.get(url(owner, "?sort=name&limit=10&offset=0"), headers=h)).json()
    page2 = (await client.get(url(owner, "?sort=name&limit=10&offset=10"), headers=h)).json()
    assert page1["total"] == page2["total"] == SYSTEM_COUNT + 1
    assert not {e["id"] for e in page1["items"]} & {e["id"] for e in page2["items"]}
    assert [e["name"] for e in page1["items"]] == sorted(
        (e["name"] for e in page1["items"]), key=str.lower
    )
    hardest = (await client.get(url(owner, "?sort=-difficulty&limit=1"), headers=h)).json()
    assert hardest["items"][0]["difficulty"] == "advanced"

    facets = (await client.get(url(owner, "/facets"), headers=h)).json()
    counts = {c["category"]: c["count"] for c in facets["categories"]}
    assert sum(counts.values()) == SYSTEM_COUNT + 1 and counts["legs"] >= 1
    assert "barbell" in facets["equipment"] and facets["equipment"] == sorted(facets["equipment"])
    for bad in ("?category=wings", "?sort=random", "?limit=500", "?source=other"):
        assert (await client.get(url(owner, bad), headers=h)).status_code == 422, bad


async def test_validation_and_unsafe_media_urls(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    h = bearer(owner.token)
    for url_value in (
        "http://example.com/video.mp4",
        "javascript:alert(1)",
        "https://user:pass@example.com/v.mp4",
        "https://127.0.0.1/v.mp4",
        "https://[::1]/v.mp4",
        "https://localhost/v.mp4",
        "https://intranet/v.mp4",
        "https://cdn.example.com/a b.mp4",
        "https://example.com/" + "a" * 500,
        "data:image/png;base64,AAAA",
    ):
        resp = await client.post(url(owner), json=payload(media_url=url_value), headers=h)
        assert resp.status_code == 422, url_value
    for bad in (
        {"name": "x"},
        {"name": "A" * 121},
        {"name": "Line\nbreak"},
        {"category": "wings"},
        {"difficulty": "expert"},
        {"default_sets": 0},
        {"default_reps": "12-8"},
        {"default_reps": "lots"},
        {"default_rest_seconds": 901},
        {"instructions": ["step"] * 21},
        {"description": "d" * 2001},
        {"gym_id": owner.gym_id},
    ):
        resp = await client.post(url(owner), json=payload(**bad), headers=h)
        assert resp.status_code == 422, bad
    minimal = await client.post(
        url(owner),
        json={
            "name": "Wall Sit",
            "category": "legs",
            "exercise_type": "strength",
            "difficulty": "beginner",
        },
        headers=h,
    )
    assert minimal.status_code == 201 and minimal.json()["equipment"] == []
