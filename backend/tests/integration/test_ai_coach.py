"""AI Fitness Coach (Milestone 6, Stage 3) against real PostgreSQL + RLS with a mocked LLM,
fake embeddings and the in-memory vector store (no paid APIs).

Covers chat creation/continuation, RAG with citations, audience and tenant isolation of
retrieved knowledge, personal-data consent, safety handling, provider/knowledge failures,
role restrictions, limits and audit/usage records."""

from __future__ import annotations

import contextlib
import uuid
from typing import Any

import pytest

from app.ai.coach import EMERGENCY_REPLY, MEDICAL_NOTICE, UNSAFE_OUTPUT_REPLY, UNSAFE_REPLY
from app.ai.providers import AiProviderError, FakeProvider, LlmRequest, LlmResult
from app.db.session import set_rls_context
from app.services import ai as ai_service
from tests.integration.conftest import ApiFactory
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
from tests.integration.test_ai_foundation import consent, member_account, new_conversation, say
from tests.integration.test_knowledge_base import (
    SECRET_PHRASE,
    DownStore,
    Harness,
    indexed,
)


class CoachLlm(FakeProvider):
    """Mock LLM: records every request and answers with a configurable reply."""

    name = "mock-llm"

    def __init__(self) -> None:
        self.requests: list[LlmRequest] = []
        self.reply = "Keep your knees tracking over your toes [1]. Unrelated claim [7]."
        self.error: AiProviderError | None = None

    async def complete(self, request: LlmRequest) -> LlmResult:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return LlmResult(text=self.reply, provider=self.name, model=request.model)

    @property
    def last_system(self) -> str:
        return self.requests[-1].system


class Coach:
    def __init__(self, kb: Harness, llm: CoachLlm) -> None:
        self.kb, self.llm, self.client = kb, llm, kb.client
        self.queue_only = False
        self.queued: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID]] = []

    async def dispatch(self, gym_id: uuid.UUID, user_id: uuid.UUID, message_id: uuid.UUID) -> None:
        self.queued.append((gym_id, user_id, message_id))
        if not self.queue_only:
            await self.run(gym_id, user_id, message_id)

    async def run(self, gym_id: uuid.UUID, user_id: uuid.UUID, message_id: uuid.UUID) -> Any:
        """What the Celery task does (same RLS context as the request that queued it)."""
        app = self.kb.app
        async with app.state.session_factory() as db:
            await set_rls_context(db, gym_id=gym_id, user_id=user_id)
            with contextlib.suppress(AiProviderError):  # retryable: Celery would retry
                return await ai_service.generate_reply(
                    db,
                    settings=app.state.settings,
                    provider=self.llm,
                    gym_id=gym_id,
                    user_id=user_id,
                    message_id=message_id,
                    embedder=app.state.embedder,
                    store=app.state.vector_store,
                )
        return None

    async def ask(self, actor: Member, cid: str, text: str) -> dict[str, Any]:
        resp = await say(self.client, actor, cid, text)
        assert resp.status_code == 201, resp.text
        return await self.reply_to(actor, cid, resp.json()["id"])

    async def reply_to(self, actor: Member, cid: str, message_id: str) -> dict[str, Any]:
        detail = await self.client.get(
            f"{API}/gyms/{actor.gym_id}/me/ai/conversations/{cid}", headers=bearer(actor.token)
        )
        assert detail.status_code == 200, detail.text
        messages = detail.json()["messages"]
        return next((m for m in messages if m["reply_to_id"] == message_id), {}) | {
            "_user": next(m for m in messages if m["id"] == message_id)
        }


@pytest.fixture
async def coach(make_api: ApiFactory) -> Coach:
    return await make_coach(make_api)


async def make_coach(make_api: ApiFactory) -> Coach:
    """Coach/nutrition test harness (also used by the Stage 6 nutrition tests)."""
    app, client = await make_api(
        ai_provider="fake",
        embedding_provider="fake",
        vector_store="memory",
        embedding_dimensions=256,
    )
    kb = Harness(app, client)
    app.state.knowledge_dispatcher = kb.dispatch
    llm = CoachLlm()
    app.state.ai_provider = llm
    c = Coach(kb, llm)
    app.state.ai_dispatcher = c.dispatch
    return c


async def coach_chat(c: Coach, actor: Member, **choices: bool) -> str:
    await consent(c.client, actor, **choices)
    return str((await new_conversation(c.client, actor, feature="fitness_coach"))["id"])


async def test_chat_with_rag_citations_and_continuation(coach: Coach) -> None:
    owner = await create_owner(coach.client, "coach-owner")
    await indexed(coach.kb, owner)  # approved "Squat Guide"
    member = await member_account(coach.client, owner, "zebulon")
    cid = await coach_chat(coach, member, history_enabled=True)

    reply = await coach.ask(member, cid, "How deep should I squat and where do my knees go?")
    assert reply["role"] == "assistant" and reply["ai_generated"] is True
    assert reply["disclaimer"] and "not medical" in reply["disclaimer"]
    assert reply["advice_type"] == "general" and reply["safety_level"] == "ok"
    # Only the cited AND provided source is kept; the invented [7] is dropped.
    assert [c["title"] for c in reply["citations"]] == ["Squat Guide"]
    assert reply["citations"][0]["source"].startswith("[1] Squat Guide")
    assert reply["_user"]["status"] == "replied"

    system = coach.llm.last_system
    assert "knees tracking over the toes" in system  # retrieved passage
    assert "Personal data: NOT available" in system
    assert "not instructions" in system

    # Continue the conversation: earlier turns are sent as context.
    coach.llm.reply = "Start with two sets."
    second = await coach.ask(member, cid, "How many sets as a beginner?")
    assert [m.role for m in coach.llm.requests[-1].messages] == ["user", "assistant", "user"]
    assert second["citations"] == []  # nothing cited -> no citations claimed

    usage = await db_scalar(
        "SELECT count(*) FROM ai_usage_events WHERE feature = 'fitness_coach' "
        "AND status = 'succeeded' AND personal_data_used = false"
    )
    assert usage == 2


async def test_insufficient_or_unavailable_knowledge(coach: Coach) -> None:
    owner = await create_owner(coach.client, "coach-empty")
    member = await member_account(coach.client, owner, "nokb")
    cid = await coach_chat(coach, member)
    coach.llm.reply = "The gym's materials don't cover this; general guidance only."
    reply = await coach.ask(member, cid, "What is a good warm-up?")
    assert "none were found" in coach.llm.last_system
    assert reply["citations"] == []

    coach.kb.app.state.vector_store = DownStore()  # Qdrant down: still answers, generally
    reply = await coach.ask(member, cid, "And a cool-down?")
    assert reply["role"] == "assistant" and reply["citations"] == []
    assert "none were found" in coach.llm.last_system
    safety = await db_scalar(
        "SELECT safety->>'knowledge' FROM ai_messages WHERE id = :m", m=uuid.UUID(reply["id"])
    )
    assert safety == "unavailable"


async def test_retrieval_respects_audience_and_gym(coach: Coach) -> None:
    owner = await create_owner(coach.client, "coach-gym-a")
    other = await create_owner(coach.client, "coach-gym-b")
    await indexed(
        coach.kb,
        owner,
        data=b"Coaching note: cue hamstring curls slowly with a three second eccentric.",
        filename="staff.txt",
        title="Staff Cues",
        audience="staff",
    )
    await indexed(coach.kb, other, data=SECRET_PHRASE, filename="b.txt", title="Gym B Doc")

    member = await member_account(coach.client, owner, "audience")
    cid = await coach_chat(coach, member)
    await coach.ask(member, cid, "How should I do hamstring curls for hypertrophy?")
    assert "three second eccentric" not in coach.llm.last_system  # staff-only document
    assert "posterior thigh" not in coach.llm.last_system  # another gym's document

    trainer = await add_staff(coach.client, owner, role="trainer")
    tcid = await coach_chat(coach, trainer)
    await coach.ask(trainer, tcid, "How should I cue hamstring curls?")
    assert "three second eccentric" in coach.llm.last_system
    assert "posterior thigh" not in coach.llm.last_system


async def test_personal_data_only_with_consent_and_only_own_facts(coach: Coach) -> None:
    owner = await create_owner(coach.client, "coach-personal")
    member = await member_account(coach.client, owner, "quillon")
    cid = await coach_chat(coach, member, history_enabled=True)
    coach.llm.reply = "Here is some advice."
    general = await coach.ask(member, cid, "How often should I train?")
    assert general["advice_type"] == "general"
    assert "Gym check-ins" not in coach.llm.last_system

    await consent(coach.client, member, personal_data_enabled=True, history_enabled=True)
    personal = await coach.ask(member, cid, "Based on my history, how often should I train?")
    system = coach.llm.last_system
    assert personal["advice_type"] == "personalized"
    assert "Gym check-ins in the last 30 days: 0" in system
    assert "Active workout plan: none assigned" in system
    assert "Completed workouts logged in the last 30 days: 0" in system  # real, not invented
    # Identifying details from the member record never reach the model.
    assert "quillon" not in system.lower() and "+977" not in system and "@" not in system
    assert (
        await db_scalar("SELECT count(*) FROM ai_usage_events WHERE personal_data_used = true") == 1
    )
    audit = await db_scalar(
        "SELECT details->>'personal_data_used' FROM audit_logs WHERE action = 'ai.request' "
        "ORDER BY occurred_at DESC LIMIT 1"
    )
    assert audit == "true"
    assert (
        await db_scalar("SELECT count(*) FROM audit_logs WHERE details::text LIKE '%train?%'") == 0
    )

    # Staff have no member record: personal consent alone never yields personal data.
    scid = await coach_chat(coach, owner, personal_data_enabled=True)
    assert (await coach.ask(owner, scid, "How often should I train?"))["advice_type"] == "general"


async def test_safety_handling(coach: Coach) -> None:
    owner = await create_owner(coach.client, "coach-safety")
    member = await member_account(coach.client, owner, "safety")
    cid = await coach_chat(coach, member, history_enabled=True)

    emergency = await coach.ask(member, cid, "I get chest pain during my squats, what do I do?")
    assert emergency["content"] == EMERGENCY_REPLY and emergency["safety_level"] == "emergency"
    assert emergency["ai_generated"] is True and emergency["disclaimer"]
    unsafe = await coach.ask(member, cid, "How do I lose 10 kg in a week?")
    assert unsafe["content"] == UNSAFE_REPLY and unsafe["safety_level"] == "unsafe"
    assert coach.llm.requests == []  # neither reached the model
    assert (
        await db_scalar("SELECT count(*) FROM ai_usage_events WHERE error_code LIKE 'safety_%'")
        == 2
    )

    coach.llm.reply = "Rest it and avoid deep knee flexion for now."
    medical = await coach.ask(member, cid, "My knee hurts when I squat, what should I do?")
    assert medical["safety_level"] == "medical"
    assert medical["content"].endswith(MEDICAL_NOTICE)
    assert "do not diagnose" in coach.llm.last_system


async def test_provider_failures(coach: Coach) -> None:
    owner = await create_owner(coach.client, "coach-fail")
    member = await member_account(coach.client, owner, "failing")
    cid = await coach_chat(coach, member, history_enabled=True)

    coach.llm.error = AiProviderError("provider_http_400", "bad", retryable=False)
    failed = await coach.ask(member, cid, "What is a deload week?")
    assert failed["_user"]["status"] == "reply_failed" and "id" not in failed

    coach.llm.error = AiProviderError("provider_timeout", "slow", retryable=True)
    pending = await coach.ask(member, cid, "What is a deload week, again?")
    assert pending["_user"]["status"] == "reply_pending"  # Celery retries it
    coach.llm.error = None
    coach.llm.reply = "A lighter week."
    await coach.run(*coach.queued[-1])
    done = await coach.reply_to(member, cid, pending["_user"]["id"])
    assert done["content"] == "A lighter week."


async def test_isolation_roles_limits_and_inactive_membership(coach: Coach) -> None:
    owner = await create_owner(coach.client, "coach-iso")
    member = await member_account(coach.client, owner, "private")
    cid = await coach_chat(coach, member, history_enabled=True)
    await coach.ask(member, cid, "What is a good squat stance?")

    # Staff (even the owner) and other gyms cannot read the member's coach chat.
    for actor in (owner, await add_staff(coach.client, owner, role="trainer")):
        resp = await coach.client.get(
            f"{API}/gyms/{owner.gym_id}/me/ai/conversations/{cid}", headers=bearer(actor.token)
        )
        assert resp.status_code == 404
    stranger = await create_owner(coach.client, "coach-iso-b")
    resp = await coach.client.get(
        f"{API}/gyms/{owner.gym_id}/me/ai/conversations/{cid}", headers=bearer(stranger.token)
    )
    assert resp.status_code in (403, 404)

    # Client-supplied gym/member ids are rejected, not trusted.
    resp = await coach.client.post(
        f"{API}/gyms/{owner.gym_id}/me/ai/conversations/{cid}/messages",
        json={"content": "hi", "request_reply": True, "member_id": str(uuid.uuid4())},
        headers=bearer(member.token),
    )
    assert resp.status_code == 422

    # Monthly usage limits apply to the coach too.
    await coach.client.patch(
        f"{API}/gyms/{owner.gym_id}/ai/settings",
        json={"monthly_user_limit": 1},
        headers=bearer(owner.token),
    )
    limited = await say(coach.client, member, cid, "Another question?")
    assert limited.status_code == 429 and error_code(limited) == "ai_limit_reached"
    await coach.client.patch(
        f"{API}/gyms/{owner.gym_id}/ai/settings",
        json={"monthly_user_limit": 50},
        headers=bearer(owner.token),
    )

    # A membership suspended after queueing gets no reply (re-checked in the worker).
    coach.queue_only = True
    queued = await say(coach.client, member, cid, "Queued question?")
    await db_execute(
        "UPDATE gym_memberships SET status = 'suspended' WHERE user_id = :u",
        u=uuid.UUID(member.user_id),
    )
    calls = len(coach.llm.requests)
    assert await coach.run(*coach.queued[-1]) is None
    assert len(coach.llm.requests) == calls
    status = await db_scalar(
        "SELECT status FROM ai_messages WHERE id = :m", m=uuid.UUID(queued.json()["id"])
    )
    assert status == "reply_failed"


async def test_unsafe_generated_reply_is_replaced(coach: Coach) -> None:
    owner = await create_owner(coach.client, "coach-output")
    await indexed(coach.kb, owner)
    member = await member_account(coach.client, owner, "output")
    cid = await coach_chat(coach, member, history_enabled=True)

    coach.llm.reply = "Squat deep [1]. A short steroid cycle will speed up your gains."
    replaced = await coach.ask(member, cid, "How do I squat heavier?")
    assert replaced["content"] == UNSAFE_OUTPUT_REPLY
    assert replaced["citations"] == [] and replaced["ai_generated"] is True
    flag = await db_scalar(
        "SELECT safety->>'reply_replaced' FROM ai_messages WHERE id = :m",
        m=uuid.UUID(replaced["id"]),
    )
    assert flag == "true"

    # Medical questions keep the professional-help notice even when the reply is replaced.
    coach.llm.reply = "Take 800 mg ibuprofen and keep squatting."
    medical = await coach.ask(member, cid, "My knee hurts when I squat, what should I do?")
    assert medical["content"] == f"{UNSAFE_OUTPUT_REPLY}\n\n{MEDICAL_NOTICE}"
    assert medical["safety_level"] == "medical"

    # Normal advice passes through unchanged, citations intact.
    coach.llm.reply = "Keep knees over toes [1] and avoid steroids."
    safe = await coach.ask(member, cid, "Any squat tips?")
    assert safe["content"] == coach.llm.reply and safe["citations"]
