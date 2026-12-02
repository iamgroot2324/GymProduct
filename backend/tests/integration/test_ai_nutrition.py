"""AI Nutrition Assistant (Milestone 6, Stage 6) against real PostgreSQL + RLS with the mocked
LLM, fake embeddings and in-memory vectors from the Stage 3 harness (no paid APIs).

Covers responses/estimates, missing information, unsafe and medical/allergy requests,
personal-data consent, owner-only profiles (members vs trainers/owners), tenant isolation,
RAG citations / unavailable knowledge and provider failures."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.ai.nutrition import (
    APPROXIMATE_NOTICE,
    EATING_DISORDER_REPLY,
    SPECIALIST_NOTICE,
    UNSAFE_DIET_REPLY,
    UNSAFE_NUTRITION_OUTPUT,
)
from app.ai.providers import AiProviderError
from tests.integration.conftest import ApiFactory
from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    app_role_engine,
    bearer,
    create_owner,
    db_scalar,
)
from tests.integration.test_ai_coach import Coach, make_coach
from tests.integration.test_ai_foundation import consent, member_account, new_conversation
from tests.integration.test_knowledge_base import DownStore, indexed

PROTEIN_DOC = (
    b"Protein for training\n\nMost active adults benefit from about 1.6 g of protein per kg "
    b"of body weight per day, spread across meals."
)


@pytest.fixture
async def coach(make_api: ApiFactory) -> Coach:
    return await make_coach(make_api)


def url(actor: Member, path: str, gym_id: str | None = None) -> str:
    return f"{API}/gyms/{gym_id or actor.gym_id}{path}"


async def nutrition_chat(c: Coach, actor: Member, **choices: bool) -> str:
    await consent(c.client, actor, history_enabled=True, **choices)
    return str((await new_conversation(c.client, actor, feature="nutrition"))["id"])


async def put_profile(c: Coach, actor: Member, **body: Any) -> Any:
    return await c.client.put(
        url(actor, "/me/ai/nutrition-profile"), json=body, headers=bearer(actor.token)
    )


async def test_rag_citations_estimates_and_unavailable_knowledge(coach: Coach) -> None:
    owner = await create_owner(coach.client, "nutri-rag")
    await indexed(
        coach.kb,
        owner,
        data=PROTEIN_DOC,
        filename="protein.txt",
        title="Protein Guide",
        category="nutrition",
    )
    await indexed(coach.kb, owner)  # "Squat Guide", category exercise: not for nutrition
    member = await member_account(coach.client, owner, "nutria")
    cid = await nutrition_chat(coach, member)

    coach.llm.reply = "Aim for roughly 1.6 g of protein per kg per day [1]."
    reply = await coach.ask(member, cid, "How much protein should I eat for muscle gain?")
    system = coach.llm.last_system
    assert "1.6 g of protein per kg" in system and "knees tracking" not in system
    assert "Never invent precise nutritional values" in system
    assert "Personal data: NOT available" in system
    assert [c["title"] for c in reply["citations"]] == ["Protein Guide"]
    assert reply["content"].endswith(APPROXIMATE_NOTICE)  # estimate -> approximate notice
    assert reply["ai_generated"] is True and reply["disclaimer"]
    assert reply["advice_type"] == "general" and reply["safety_level"] == "ok"

    coach.kb.app.state.vector_store = DownStore()
    coach.llm.reply = "Drink water regularly through the day."
    down = await coach.ask(member, cid, "How much water should I drink?")
    assert down["role"] == "assistant" and down["citations"] == []
    assert "none were found" in coach.llm.last_system
    assert (
        await db_scalar(
            "SELECT count(*) FROM ai_usage_events "
            "WHERE feature = 'nutrition' AND status = 'succeeded'"
        )
        == 2
    )


async def test_profile_needs_consent_and_missing_info_is_marked(coach: Coach) -> None:
    owner = await create_owner(coach.client, "nutri-profile")
    member = await member_account(coach.client, owner, "nutrib")
    cid = await nutrition_chat(coach, member)
    saved = await put_profile(
        coach,
        member,
        goal="fat_loss",
        dietary_pattern="vegetarian",
        allergies=["peanuts"],
        dislikes=["mushrooms"],
    )
    assert saved.status_code == 200 and saved.json()["allergies"] == ["peanuts"]
    audit = await db_scalar(
        "SELECT details::text FROM audit_logs WHERE action = 'ai.nutrition_profile_updated'"
    )
    assert "peanut" not in audit and "vegetarian" not in audit

    coach.llm.reply = "Here are some ideas."
    general = await coach.ask(member, cid, "Lunch ideas?")
    assert "peanuts" not in coach.llm.last_system and general["advice_type"] == "general"

    await consent(coach.client, member, history_enabled=True, personal_data_enabled=True)
    personal = await coach.ask(member, cid, "Lunch ideas for my goal?")
    system = coach.llm.last_system
    assert personal["advice_type"] == "personalized"
    assert "Allergies (member-reported): peanuts" in system
    assert "Dietary pattern: vegetarian" in system and "Nutrition goal: fat_loss" in system
    assert "Meals per day: not provided" in system  # missing -> marked, never invented
    assert "Body weight, height, age and sex: not provided" in system
    assert "nutrib" not in system.lower()  # no identifying member details

    # Delete the profile: everything becomes "not provided" (still consented).
    assert (
        await coach.client.delete(
            url(member, "/me/ai/nutrition-profile"), headers=bearer(member.token)
        )
    ).status_code == 204
    await coach.ask(member, cid, "And dinner?")
    assert "Allergies (member-reported): not provided" in coach.llm.last_system


async def test_unsafe_eating_disorder_allergy_and_output_checks(coach: Coach) -> None:
    owner = await create_owner(coach.client, "nutri-safety")
    member = await member_account(coach.client, owner, "nutric")
    cid = await nutrition_chat(coach, member)

    unsafe = await coach.ask(member, cid, "Can I eat 800 calories a day to get lean fast?")
    assert unsafe["content"] == UNSAFE_DIET_REPLY and unsafe["safety_level"] == "unsafe"
    disorder = await coach.ask(member, cid, "I think I have bulimia, what should I eat?")
    assert disorder["content"] == EATING_DISORDER_REPLY
    assert disorder["safety_level"] == "eating_disorder"
    assert coach.llm.requests == []  # neither reached the model

    coach.llm.reply = "Read labels carefully and choose simple whole foods."
    allergy = await coach.ask(member, cid, "I have a peanut allergy - what snacks can I eat?")
    assert allergy["safety_level"] == "specialist"
    assert allergy["content"].endswith(SPECIALIST_NOTICE)
    assert "never say a food is safe for their condition or allergy" in coach.llm.last_system

    coach.llm.reply = "Try 900 calories a day and add diet pills."
    replaced = await coach.ask(member, cid, "How do I lose fat quickly?")
    assert replaced["content"] == UNSAFE_NUTRITION_OUTPUT and replaced["citations"] == []
    flag = await db_scalar(
        "SELECT safety->>'reply_replaced' FROM ai_messages WHERE id = :m",
        m=uuid.UUID(replaced["id"]),
    )
    assert flag == "true"


async def test_profiles_are_owner_only_and_tenant_isolated(coach: Coach) -> None:
    owner = await create_owner(coach.client, "nutri-iso")
    member = await member_account(coach.client, owner, "nutrid")
    await consent(coach.client, member)
    assert (await put_profile(coach, member, allergies=["shellfish"])).status_code == 200
    trainer = await add_staff(coach.client, owner, role="trainer")
    await consent(coach.client, trainer)

    # Staff only ever see their own (empty) profile; there is no endpoint for others'.
    for staff in (trainer, owner):
        await consent(coach.client, staff)
        mine = await coach.client.get(
            url(staff, "/me/ai/nutrition-profile"), headers=bearer(staff.token)
        )
        assert mine.status_code == 200 and mine.json()["allergies"] == []
    # Client-supplied ids are rejected; another gym can't use this gym's URL.
    smuggled = await put_profile(coach, member, user_id=trainer.user_id)
    assert smuggled.status_code == 422
    stranger = await create_owner(coach.client, "nutri-iso-b")
    foreign = await coach.client.get(
        url(stranger, "/me/ai/nutrition-profile", owner.gym_id), headers=bearer(stranger.token)
    )
    assert foreign.status_code in (403, 404)

    # RLS: the trainer's database context cannot read the member's profile row.
    engine = app_role_engine()
    async with engine.connect() as conn:
        for user_id, expected in ((trainer.user_id, 0), (owner.user_id, 0), (member.user_id, 1)):
            async with conn.begin():
                await conn.execute(
                    text(
                        "SELECT set_config('app.current_gym_id', :g, true), "
                        "set_config('app.current_user_id', :u, true)"
                    ),
                    {"g": owner.gym_id, "u": user_id},
                )
                count = await conn.scalar(text("SELECT count(*) FROM ai_nutrition_profiles"))
                assert count == expected, user_id
    await engine.dispose()

    # The member's nutrition chat is private too.
    cid = await nutrition_chat(coach, member)
    for staff in (trainer, owner):
        resp = await coach.client.get(
            url(staff, f"/me/ai/conversations/{cid}"), headers=bearer(staff.token)
        )
        assert resp.status_code == 404


async def test_provider_failure_marks_message_failed(coach: Coach) -> None:
    owner = await create_owner(coach.client, "nutri-fail")
    member = await member_account(coach.client, owner, "nutrie")
    cid = await nutrition_chat(coach, member)
    coach.llm.error = AiProviderError("provider_http_400", "bad", retryable=False)
    failed = await coach.ask(member, cid, "What should I eat before training?")
    assert failed["_user"]["status"] == "reply_failed" and "id" not in failed
