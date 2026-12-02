"""AI Gym Business Intelligence (Milestone 6, Stage 8) against real PostgreSQL + RLS: figures
from real records, no member-level data, role restrictions, tenant isolation, the gym AI
switch, and the business chat that only sees aggregates."""

from __future__ import annotations

import json
from typing import Any

import pytest
from httpx import AsyncClient

from app.ai.providers import AiProviderError
from app.services.ai import BUSINESS_NOTICE
from tests.integration.conftest import ApiFactory
from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    bearer,
    create_owner,
    error_code,
    pay,
    sell,
)
from tests.integration.test_ai_coach import Coach, make_coach
from tests.integration.test_ai_foundation import consent, member_account, new_conversation


def url(actor: Member, gym_id: str | None = None) -> str:
    return f"{API}/gyms/{gym_id or actor.gym_id}/ai/business/overview"


async def overview(client: AsyncClient, actor: Member, **params: Any) -> Any:
    return await client.get(url(actor), params=params, headers=bearer(actor.token))


async def test_overview_from_real_records_without_member_data(client: AsyncClient) -> None:
    owner = await create_owner(client, "bi-owner")
    await consent(client, owner)
    sold = await sell(client, owner, price="2000.00", full_name="Zelda Quintus")
    paid = await pay(client, owner, sold["invoice"]["id"], "2000.00", method="cash")
    assert paid.status_code == 201, paid.text

    resp = await overview(client, owner)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ai_generated"] is True and "estimate" in data["disclaimer"]
    assert data["subscriptions"]["active"] == 1
    assert data["subscriptions"]["members_with_active_membership"] == 1
    assert data["members"]["by_status"] == {"active": 1}
    assert data["members"]["new_by_month"][-1]["new_members"] == 1
    current = data["revenue_by_month"][-1]
    assert (current["collected"], current["payments"]) == ("2000.00", 1)
    assert data["payment_methods_90_days"] == [
        {"method": "cash", "payments": 1, "collected": "2000.00"}
    ]
    assert len(data["revenue_by_month"]) == 6 and len(data["attendance"]["visits_by_week"]) == 12
    # Too little history: insufficiency is reported, no estimate is invented.
    assert data["estimates"] == []
    assert any("renewal" in s for s in data["insufficient"])
    text = json.dumps(data)
    assert "Zelda" not in text and "Quintus" not in text and "9841" not in text

    # Tenant isolation: another gym sees only its own (empty) figures.
    other = await create_owner(client, "bi-other")
    await consent(client, other)
    theirs = (await overview(client, other)).json()
    assert theirs["subscriptions"]["active"] == 0
    assert all(r["collected"] == "0.00" for r in theirs["revenue_by_month"])
    foreign = await client.get(url(other, owner.gym_id), headers=bearer(other.token))
    assert foreign.status_code in (403, 404)

    assert (await overview(client, owner, months=2)).status_code == 422
    # The gym's AI switch disables business insights too.
    await client.patch(
        f"{API}/gyms/{owner.gym_id}/ai/settings",
        json={"enabled": False},
        headers=bearer(owner.token),
    )
    disabled = await overview(client, owner)
    assert disabled.status_code == 503


async def test_only_owners_and_managers(client: AsyncClient) -> None:
    owner = await create_owner(client, "bi-roles")
    manager = await add_staff(client, owner, role="manager")
    trainer = await add_staff(client, owner, role="trainer")
    receptionist = await add_staff(client, owner, role="receptionist")
    member = await member_account(client, owner, "bimember")
    for actor in (manager, trainer, receptionist, member):
        await consent(client, actor)
    assert (await overview(client, manager)).status_code == 200
    for actor in (trainer, receptionist, member):
        assert (await overview(client, actor)).status_code == 403
    no_consent = await create_owner(client, "bi-noconsent")
    assert error_code(await overview(client, no_consent)) == "ai_consent_required"


@pytest.fixture
async def coach(make_api: ApiFactory) -> Coach:
    return await make_coach(make_api)


async def test_business_chat_sees_only_aggregates(coach: Coach) -> None:
    owner = await create_owner(coach.client, "bi-chat")
    sold = await sell(coach.client, owner, price="1500.00", full_name="Yorick Vandermeer")
    await pay(coach.client, owner, sold["invoice"]["id"], "1500.00", method="cash")
    await consent(coach.client, owner, history_enabled=True)
    conv = await new_conversation(coach.client, owner, feature="business_intelligence")
    coach.llm.reply = "This month you collected 1500.00."
    reply = await coach.ask(owner, conv["id"], "How much revenue did we collect this month?")
    system = coach.llm.last_system
    assert "Gym business metrics (JSON)" in system and '"collected":"1500.00"' in system
    assert "Never invent" in system
    assert "Yorick" not in system and "Vandermeer" not in system
    assert reply["content"].endswith(BUSINESS_NOTICE) and reply["citations"] == []

    trainer = await add_staff(coach.client, owner, role="trainer")
    await consent(coach.client, trainer)
    blocked = await coach.client.post(
        f"{API}/gyms/{owner.gym_id}/me/ai/conversations",
        json={"feature": "business_intelligence"},
        headers=bearer(trainer.token),
    )
    assert blocked.status_code == 403

    coach.llm.error = AiProviderError("provider_http_500", "down", retryable=False)
    failed = await coach.ask(owner, conv["id"], "And last month?")
    assert failed["_user"]["status"] == "reply_failed"
