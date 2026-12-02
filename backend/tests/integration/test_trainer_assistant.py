"""AI Trainer Assistant (Milestone 6, Stage 7) against real PostgreSQL + RLS: roster report,
member summaries from recorded data, consent, trainer links, privacy of nutrition data,
plan drafts that require review, the trainer chat and tenant isolation."""

from __future__ import annotations

import json
from typing import Any

import pytest
from httpx import AsyncClient

from app.ai.providers import AiProviderError
from tests.integration.conftest import ApiFactory
from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    bearer,
    create_owner,
    db_scalar,
    error_code,
)
from tests.integration.test_ai_coach import Coach, make_coach
from tests.integration.test_ai_foundation import consent, member_account, new_conversation
from tests.integration.test_knowledge_base import indexed
from tests.integration.test_progress_predictions import synthetic_history
from tests.integration.test_trainers import trainer_login
from tests.integration.test_workout_assignments import as_member, link
from tests.integration.test_workout_tracking import world


def url(actor: Member, path: str, gym_id: str | None = None) -> str:
    return f"{API}/gyms/{gym_id or actor.gym_id}/trainer-assistant{path}"


async def get(client: AsyncClient, actor: Member, path: str) -> Any:
    return await client.get(url(actor, path), headers=bearer(actor.token))


async def test_report_summary_consent_links_and_privacy(client: AsyncClient) -> None:
    w = await world(client, "ta-roster")
    await synthetic_history(w, weeks=8)
    member_id = w.member["id"]
    profile, token = await trainer_login(client, w.owner)
    trainer = as_member(token, w.owner.gym_id)
    for actor in (w.owner, trainer, w.me):
        await consent(client, actor)
    # The member's private nutrition profile must never appear in staff output.
    await client.put(
        f"{API}/gyms/{w.owner.gym_id}/me/ai/nutrition-profile",
        json={"allergies": ["sesame"]},
        headers=bearer(w.me.token),
    )

    empty = (await get(client, trainer, "/report")).json()
    assert empty["members"] == []  # trainer not linked to anyone yet
    denied = await get(client, trainer, f"/members/{member_id}/summary")
    assert error_code(denied) == "member_not_linked_to_trainer"
    await link(client, w.owner, profile["id"], member_id)

    report = (await get(client, trainer, "/report")).json()
    [row] = report["members"]
    assert row["consent"] is False and row["facts"] is None  # no personal-data consent
    no_consent = await get(client, trainer, f"/members/{member_id}/summary")
    assert error_code(no_consent) == "personal_data_consent_required"

    await consent(client, w.me, personal_data_enabled=True)
    row = (await get(client, trainer, "/report")).json()["members"][0]
    facts = row["facts"]
    assert facts["active_plan"] == "Strength Foundations" and facts["planned_last_28"] == 8
    assert 0 < facts["workouts_last_28"] <= 4  # one synthetic workout per week
    summary_resp = await get(client, trainer, f"/members/{member_id}/summary")
    assert summary_resp.status_code == 200, summary_resp.text
    summary = summary_resp.json()
    assert len(summary["facts"]["weekly_completed"]) == 8
    assert summary["narrative"][0].startswith(f"{facts['workouts_last_28']} completed workout")
    assert summary["suggestions"] and all(s["evidence"] for s in summary["suggestions"])
    assert summary["progress"]["strength"][0]["name"] == "Barbell Bench Press - estimated 1RM"
    assert summary["ai_generated"] is True and "not medical advice" in summary["disclaimer"]
    for payload in (summary, report):
        assert "sesame" not in json.dumps(payload)

    # Members and other gyms cannot use the assistant.
    assert (await get(client, w.me, "/report")).status_code == 403
    receptionist = await add_staff(client, w.owner, role="receptionist")
    assert (await get(client, receptionist, "/report")).status_code == 403
    other = await create_owner(client, "ta-other")
    await consent(client, other)
    assert (await get(client, other, f"/members/{member_id}/summary")).status_code == 404
    foreign = await client.get(
        url(other, "/report", gym_id=w.owner.gym_id), headers=bearer(other.token)
    )
    assert foreign.status_code in (403, 404)
    audit = await db_scalar(
        "SELECT string_agg(details::text, '|') FROM audit_logs "
        "WHERE details->>'feature' = 'trainer_assistant'"
    )
    assert "Strength" not in audit and "sesame" not in audit


async def test_plan_suggestions_require_review_and_respect_restrictions(
    client: AsyncClient,
) -> None:
    w = await world(client, "ta-plans")
    await consent(client, w.owner)
    plans_before = await db_scalar("SELECT count(*) FROM workout_plans")
    resp = await client.post(
        url(w.owner, "/plan-suggestions"),
        json={"goal": "strength", "experience_level": "intermediate", "days_per_week": 3},
        headers=bearer(w.owner.token),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["requires_review"] is True and body["ai_generated"] is True
    plan = body["plan"]
    assert len(plan["days"]) == 3 and all(day["items"] for day in plan["days"])
    assert await db_scalar("SELECT count(*) FROM workout_plans") == plans_before  # not saved

    # The draft is accepted unchanged by the existing plan builder - as a DRAFT.
    saved = await client.post(
        f"{API}/gyms/{w.owner.gym_id}/workout-plans", json=plan, headers=bearer(w.owner.token)
    )
    assert saved.status_code == 201, saved.text
    assert saved.json()["status"] == "draft"

    # Member-specific drafts respect recorded restrictions.
    await client.put(
        f"{API}/gyms/{w.owner.gym_id}/members/{w.member['id']}/training-restrictions",
        json={"avoid_categories": ["legs"]},
        headers=bearer(w.owner.token),
    )
    resp = await client.post(
        url(w.owner, f"/members/{w.member['id']}/plan-suggestions"),
        json={"days_per_week": 2},
        headers=bearer(w.owner.token),
    )
    assert resp.status_code == 200, resp.text
    ids = [i["exercise_id"] for d in resp.json()["plan"]["days"] for i in d["items"]]
    assert ids
    legs = await db_scalar(
        "SELECT count(*) FROM exercises WHERE category = 'legs' AND id::text = ANY(:ids)", ids=ids
    )
    assert legs == 0
    assert "restrictions were applied" in " ".join(resp.json()["reasons"])
    smuggled = await client.post(
        url(w.owner, "/plan-suggestions"),
        json={"member_id": w.member["id"]},
        headers=bearer(w.owner.token),
    )
    assert smuggled.status_code == 422


@pytest.fixture
async def coach(make_api: ApiFactory) -> Coach:
    return await make_coach(make_api)


async def test_trainer_chat_uses_staff_knowledge_without_member_data(coach: Coach) -> None:
    owner = await create_owner(coach.client, "ta-chat")
    await indexed(
        coach.kb,
        owner,
        data=b"Coaching cue: brace before every heavy squat repetition.",
        filename="cues.txt",
        title="Coaching Cues",
        audience="staff",
    )
    trainer = await add_staff(coach.client, owner, role="trainer")
    await consent(coach.client, trainer, history_enabled=True)
    conv = await new_conversation(coach.client, trainer, feature="trainer_assistant")
    coach.llm.reply = "Cue a brace before each rep [1]."
    reply = await coach.ask(trainer, conv["id"], "How should I cue heavy squats?")
    assert [c["title"] for c in reply["citations"]] == ["Coaching Cues"]
    system = coach.llm.last_system
    assert "NO access to any member's records" in system and "brace before every" in system

    member = await member_account(coach.client, owner, "tamember")
    await consent(coach.client, member)
    blocked = await coach.client.post(
        f"{API}/gyms/{owner.gym_id}/me/ai/conversations",
        json={"feature": "trainer_assistant"},
        headers=bearer(member.token),
    )
    assert blocked.status_code == 403 and error_code(blocked) == "ai_feature_not_allowed"

    coach.llm.error = AiProviderError("provider_http_500", "down", retryable=False)
    failed = await coach.ask(trainer, conv["id"], "What about deadlifts?")
    assert failed["_user"]["status"] == "reply_failed"
