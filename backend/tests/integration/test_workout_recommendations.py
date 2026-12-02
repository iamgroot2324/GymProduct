"""Workout recommendations (Milestone 6, Stage 4) against real PostgreSQL + RLS: personal-data
consent, real history, role restrictions (members, linked/unlinked trainers, owners),
tenant isolation, restrictions, alternatives, pain handling and audit."""

from __future__ import annotations

from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from tests.integration.helpers import (
    API,
    Member,
    app_role_engine,
    bearer,
    create_owner,
    db_scalar,
    error_code,
)
from tests.integration.test_ai_foundation import consent
from tests.integration.test_trainers import trainer_login
from tests.integration.test_workout_assignments import as_member, link
from tests.integration.test_workout_tracking import World, post, put_set, start, world


def url(actor: Member, path: str, gym_id: str | None = None) -> str:
    return f"{API}/gyms/{gym_id or actor.gym_id}{path}"


async def recommend(
    client: AsyncClient, actor: Member, path: str = "/me/workout-recommendations", **body: Any
) -> Any:
    return await client.post(url(actor, path), json=body, headers=bearer(actor.token))


async def complete_upper_body(client: AsyncClient, w: World) -> None:
    """A real completed workout: bench press 3 sets (day 3 of 'Strength Foundations')."""
    wo = (await start(client, w, 3)).json()
    bench, plank = wo["exercises"]
    for n, (reps, kg) in enumerate([(6, "50"), (6, "50"), (6, "50")], start=1):
        assert (
            await put_set(client, w, wo["id"], bench["id"], n, reps=reps, weight_kg=kg)
        ).status_code == 200
    await post(client, w, f"/me/workouts/{wo['id']}/exercises/{bench['id']}/complete")
    await post(
        client, w, f"/me/workouts/{wo['id']}/exercises/{plank['id']}/skip", {"reason": "time"}
    )
    assert (await post(client, w, f"/me/workouts/{wo['id']}/complete")).status_code == 200


async def test_member_general_then_personalized_with_consent(client: AsyncClient) -> None:
    w = await world(client, "rec-member")
    no_consent = await recommend(client, w.me)
    assert no_consent.status_code == 403 and error_code(no_consent) == "ai_consent_required"

    await consent(client, w.me)  # AI on, personal data OFF
    await complete_upper_body(client, w)
    general = (await recommend(client, w.me)).json()
    assert general["ai_generated"] is True and "not medical advice" in general["disclaimer"]
    assert general["personalized"] is False and general["goal"] == "general_fitness"
    assert "your workout history (with your consent)" not in general["data_used"]
    assert general["exercises"] and all(e["reasons"] for e in general["exercises"])
    assert all(e["suggested_load_kg"] is None for e in general["exercises"])

    await consent(client, w.me, personal_data_enabled=True)
    personal = (await recommend(client, w.me, minutes=60)).json()
    assert personal["personalized"] is True
    assert (personal["goal"], personal["level"]) == ("strength", "beginner")  # from their plan
    assert any("taken from your current workout plan" in r for r in personal["reasons"])
    assert any(r.startswith("You trained chest on") for r in personal["reasons"])  # recovery
    assert all(e["category"] != "chest" for e in personal["exercises"])
    assert personal["estimated_minutes"] <= 60

    audits = await db_scalar(
        "SELECT string_agg(details->>'personal_data_used', ',' ORDER BY occurred_at) "
        "FROM audit_logs WHERE action = 'ai.request'"
    )
    assert audits == "false,true"


async def test_roles_trainer_links_consent_and_isolation(client: AsyncClient) -> None:
    w = await world(client, "rec-roles")
    member_id = w.member["id"]
    path = f"/members/{member_id}/workout-recommendations"
    await consent(client, w.owner)
    await consent(client, w.me)  # no personal-data consent

    by_owner = await recommend(client, w.owner, path, goal="strength", days_per_week=3)
    assert by_owner.status_code == 200, by_owner.text
    body = by_owner.json()
    assert body["personalized"] is False  # the member's consent decides, not the staff's
    assert body["plan_suggestions"][0]["name"] == "Strength Foundations"
    assert "Matches the goal 'strength'." in body["plan_suggestions"][0]["reasons"]

    await consent(client, w.me, personal_data_enabled=True)
    assert (await recommend(client, w.owner, path)).json()["personalized"] is True

    # Trainers: only members linked to them.
    trainer_profile, token = await trainer_login(client, w.owner)
    trainer = as_member(token, w.owner.gym_id)
    await consent(client, trainer)
    denied = await recommend(client, trainer, path)
    assert denied.status_code == 403 and error_code(denied) == "member_not_linked_to_trainer"
    await link(client, w.owner, trainer_profile["id"], member_id)
    assert (await recommend(client, trainer, path)).status_code == 200

    # Members cannot use staff endpoints, even for themselves.
    assert (await recommend(client, w.me, path)).status_code == 403
    # Client-supplied ids are rejected.
    smuggled = await recommend(client, w.me, member_id=member_id)
    assert smuggled.status_code == 422
    smuggled = await recommend(client, w.me, gym_id=w.owner.gym_id)
    assert smuggled.status_code == 422

    # Other gyms: neither via their own gym nor by naming this gym.
    other = await create_owner(client, "rec-other")
    await consent(client, other)
    assert (await recommend(client, other, path)).status_code == 404
    foreign = await client.post(
        url(other, path, gym_id=w.owner.gym_id), json={}, headers=bearer(other.token)
    )
    assert foreign.status_code in (403, 404)


async def test_restrictions_alternatives_and_pain(client: AsyncClient) -> None:
    w = await world(client, "rec-restrict")
    member_id = w.member["id"]
    await consent(client, w.me)
    rpath = f"/members/{member_id}/training-restrictions"
    bench_id = str(await db_scalar("SELECT id FROM exercises WHERE name = 'Barbell Bench Press'"))

    bad = await client.put(
        url(w.owner, rpath),
        json={"avoid_exercise_ids": ["00000000-0000-0000-0000-000000000001"]},
        headers=bearer(w.owner.token),
    )
    assert bad.status_code == 422
    saved = await client.put(
        url(w.owner, rpath),
        json={
            "avoid_categories": ["legs"],
            "avoid_exercise_types": ["plyometric"],
            "avoid_exercise_ids": [bench_id],
            "max_difficulty": "intermediate",
            "note": "Per physio: no heavy leg work",
        },
        headers=bearer(w.owner.token),
    )
    assert saved.status_code == 200, saved.text
    mine = await client.get(url(w.me, "/me/training-restrictions"), headers=bearer(w.me.token))
    assert mine.json()["avoid_categories"] == ["legs"]
    # Members cannot change restrictions recorded by staff.
    edit = await client.put(url(w.me, rpath), json={}, headers=bearer(w.me.token))
    assert edit.status_code == 403
    audit = await db_scalar(
        "SELECT details::text FROM audit_logs WHERE action = 'training.restrictions_updated'"
    )
    assert "physio" not in audit and '"has_note": true' in audit

    result = (
        await recommend(
            client, w.me, goal="muscle_building", experience_level="advanced", minutes=90
        )
    ).json()
    assert result["exercises"]
    assert all(e["category"] != "legs" for e in result["exercises"])
    assert all(e["exercise_id"] != bench_id for e in result["exercises"])
    assert any("restrictions" in n for n in result["safety_notes"])

    alts = await client.post(
        url(w.me, "/me/exercise-alternatives"),
        json={"exercise_id": bench_id, "available_equipment": ["dumbbells", "flat bench"]},
        headers=bearer(w.me.token),
    )
    assert alts.status_code == 200, alts.text
    found = alts.json()["alternatives"]
    assert found and all(a["category"] == "chest" for a in found)
    assert all("barbell" not in " ".join(a["equipment"]).lower() for a in found)
    assert alts.json()["ai_generated"] is True

    pain = (await recommend(client, w.me, current_pain=True)).json()
    assert pain["exercises"] == [] and "don't train through pain" in pain["safety_notes"][0]

    # RLS: another gym's context sees no restriction rows (they exist for this gym).
    other = await create_owner(client, "rec-rls")
    engine = app_role_engine()
    async with engine.connect() as conn, conn.begin():
        await conn.execute(
            text("SELECT set_config('app.current_gym_id', :g, true)"), {"g": other.gym_id}
        )
        assert await conn.scalar(text("SELECT count(*) FROM member_training_restrictions")) == 0
        consented = await conn.scalar(
            text("SELECT app_ai_member_personal_consent(:m)"), {"m": member_id}
        )
        assert consented is False  # the consent helper is scoped to the current gym too
    await engine.dispose()
    assert await db_scalar("SELECT count(*) FROM member_training_restrictions") == 1
