"""Progress predictions (Milestone 6, Stage 5) against real PostgreSQL + RLS: consent
enforcement, member/trainer/owner permissions, tenant isolation, insufficient data and
predictions from SYNTHETIC workout history inserted for the test member only."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from tests.integration.helpers import (
    API,
    Member,
    bearer,
    db_scalar,
    error_code,
    owner_engine,
)
from tests.integration.test_ai_foundation import consent
from tests.integration.test_trainers import trainer_login
from tests.integration.test_workout_assignments import as_member, link
from tests.integration.test_workout_tracking import World, world


def url(actor: Member, path: str, gym_id: str | None = None) -> str:
    return f"{API}/gyms/{gym_id or actor.gym_id}{path}"


async def predictions(
    client: AsyncClient, actor: Member, path: str = "/me/progress-predictions", **params: Any
) -> Any:
    return await client.get(url(actor, path), params=params, headers=bearer(actor.token))


async def synthetic_history(w: World, weeks: int = 10) -> None:
    """SYNTHETIC test data: one bench-press workout per week with steadily rising weights,
    recorded the way the app does (in progress -> sets -> completed)."""
    engine = owner_engine()
    async with engine.begin() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT d.id, i.id, i.exercise_id FROM workout_plan_items i "
                    "JOIN workout_plan_days d ON d.id = i.day_id "
                    "JOIN workout_assignments a ON a.plan_version_id = d.version_id "
                    "WHERE a.id = :a AND i.exercise_name = 'Barbell Bench Press'"
                ),
                {"a": w.assignment["id"]},
            )
        ).one()
        day_id, item_id, exercise_id = row
        today = datetime.now(UTC).date()
        for week in range(weeks):
            day = today - timedelta(weeks=weeks - week, days=today.weekday())
            at = datetime(day.year, day.month, day.day, 18, tzinfo=UTC)
            log_id, ex_log_id = uuid.uuid4(), uuid.uuid4()
            ids = {"gym": w.owner.gym_id, "member": w.member["id"], "a": w.assignment["id"]}
            await conn.execute(
                text(
                    "INSERT INTO workout_logs (id, gym_id, member_id, assignment_id, day_id, "
                    "workout_date, status, started_at) VALUES (:id, :gym, :member, :a, :day, "
                    ":date, 'in_progress', :at)"
                ),
                {"id": log_id, "day": day_id, "date": day, "at": at, **ids},
            )
            await conn.execute(
                text(
                    "INSERT INTO workout_exercise_logs (id, gym_id, workout_log_id, plan_item_id, "
                    "exercise_id, status, completed_at) VALUES (:id, :gym, :log, :item, :ex, "
                    "'completed', :at)"
                ),
                {
                    "id": ex_log_id,
                    "gym": w.owner.gym_id,
                    "log": log_id,
                    "item": item_id,
                    "ex": exercise_id,
                    "at": at,
                },
            )
            for n in (1, 2, 3):
                await conn.execute(
                    text(
                        "INSERT INTO workout_set_logs (id, gym_id, exercise_log_id, set_number, "
                        "reps, weight_kg, recorded_at) VALUES (:id, :gym, :ex, :n, 5, :kg, :at)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "gym": w.owner.gym_id,
                        "ex": ex_log_id,
                        "n": n,
                        "kg": 40 + 2.5 * week,
                        "at": at,
                    },
                )
            await conn.execute(
                text(
                    "UPDATE workout_logs SET status = 'completed', completed_at = :at "
                    "WHERE id = :id"
                ),
                {"at": at, "id": log_id},
            )
    await engine.dispose()


async def test_consent_insufficient_data_and_predictions(client: AsyncClient) -> None:
    w = await world(client, "pred-member")
    await consent(client, w.me)  # AI on, personal data OFF
    denied = await predictions(client, w.me)
    assert denied.status_code == 403 and error_code(denied) == "personal_data_consent_required"

    await consent(client, w.me, personal_data_enabled=True)
    empty = (await predictions(client, w.me)).json()
    assert empty["consistency"] is None and empty["strength"] == []
    assert empty["insufficient"] and empty["ai_generated"] is True

    await synthetic_history(w)
    body = (await predictions(client, w.me, horizon_weeks=6)).json()
    assert body["data_summary"]["completed_workouts"] == 10
    consistency, bench = body["consistency"], body["strength"][0]
    assert consistency["validation"]["method"].startswith("rolling-origin")
    assert bench["name"] == "Barbell Bench Press - estimated 1RM"
    assert bench["model"] == "linear_trend" and bench["validation"]["trend_beats_baseline"]
    assert len(bench["forecast"]) == 6
    last = bench["history"][-1]["value"]
    for h, point in enumerate(bench["forecast"], start=1):
        assert point["low"] <= point["value"] <= point["high"]
        assert point["value"] <= last * 1.025**h + 0.1  # safe-rate cap
    assert "10 logged sessions" in bench["supporting_data"]
    assert "not guarantees" in body["disclaimer"]
    assert any(g["metric"] == "plan adherence" for g in body["goal_progress"])

    # Audit: request recorded without workout details.
    audit = await db_scalar(
        "SELECT details::text FROM audit_logs WHERE action = 'ai.request' "
        "AND details->>'feature' = 'progress_prediction' ORDER BY occurred_at DESC LIMIT 1"
    )
    assert '"strength": 1' in audit
    assert "Bench" not in audit and "kg" not in audit and "2026-" not in audit


async def test_permissions_and_isolation(client: AsyncClient) -> None:
    w = await world(client, "pred-roles")
    await synthetic_history(w, weeks=6)
    path = f"/members/{w.member['id']}/progress-predictions"
    await consent(client, w.owner)
    await consent(client, w.me)

    # Staff need the MEMBER's personal-data consent too.
    assert error_code(await predictions(client, w.owner, path)) == "personal_data_consent_required"
    await consent(client, w.me, personal_data_enabled=True)
    assert (await predictions(client, w.owner, path)).status_code == 200

    trainer_profile, token = await trainer_login(client, w.owner)
    trainer = as_member(token, w.owner.gym_id)
    await consent(client, trainer)
    unlinked = await predictions(client, trainer, path)
    assert unlinked.status_code == 403 and error_code(unlinked) == "member_not_linked_to_trainer"
    await link(client, w.owner, trainer_profile["id"], w.member["id"])
    assert (await predictions(client, trainer, path)).status_code == 200

    # Members: no staff endpoint; a smuggled member_id is ignored (own data only).
    assert (await predictions(client, w.me, path)).status_code == 403
    other = await world(client, "pred-other")
    await consent(client, other.me, personal_data_enabled=True)
    own = (await predictions(client, other.me, member_id=w.member["id"])).json()
    assert own["data_summary"]["completed_workouts"] == 0

    # Other gyms: 404 via their gym, 403/404 naming this gym.
    await consent(client, other.owner)
    assert (await predictions(client, other.owner, path)).status_code == 404
    foreign = await client.get(
        url(other.owner, path, gym_id=w.owner.gym_id), headers=bearer(other.owner.token)
    )
    assert foreign.status_code in (403, 404)
    # Bad horizon rejected.
    assert (await predictions(client, w.me, horizon_weeks=52)).status_code == 422
