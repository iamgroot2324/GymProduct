"""AI foundation (Milestone 6, Stage 1): provider configuration without keys, consent and
withdrawal, conversation ownership and RLS, replies with usage tracking (no invented
tokens/costs), limits, authorization, validation and maintenance."""

from __future__ import annotations

import contextlib
import uuid
from decimal import Decimal
from typing import Any
from unittest import mock

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from app.ai.providers import (
    AiProviderError,
    AnthropicProvider,
    DisabledProvider,
    FakeProvider,
    LlmResult,
    build_provider,
)
from app.jobs import ai_generate_reply, ai_maintenance
from app.services.ai import estimate_cost
from tests.integration.conftest import ApiFactory
from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    app_role_engine,
    bearer,
    create_owner,
    db_execute,
    db_scalar,
    error_code,
)
from tests.integration.test_attendance import member_login
from tests.integration.test_workout_assignments import member
from tests.settings import make_settings


def url(actor: Member, path: str) -> str:
    return f"{API}/gyms/{actor.gym_id}{path}"


async def fake_api(make_api: ApiFactory, **overrides: Any) -> tuple[Any, AsyncClient]:
    """App with the offline fake provider and replies run inline (no Celery needed)."""
    app, client = await make_api(ai_provider="fake", **overrides)

    async def inline(gym_id: uuid.UUID, user_id: uuid.UUID, message_id: uuid.UUID) -> None:
        await ai_generate_reply(
            app.state.settings,
            gym_id=gym_id,
            user_id=user_id,
            message_id=message_id,
            engine=app.state.engine,
        )

    app.state.ai_dispatcher = inline
    return app, client


async def consent(client: AsyncClient, actor: Member, **choices: bool) -> dict[str, Any]:
    body = {"ai_enabled": True, "personal_data_enabled": False, "history_enabled": False, **choices}
    resp = await client.put(url(actor, "/me/ai/consent"), json=body, headers=bearer(actor.token))
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


async def new_conversation(client: AsyncClient, actor: Member, **body: Any) -> dict[str, Any]:
    resp = await client.post(
        url(actor, "/me/ai/conversations"), json=body, headers=bearer(actor.token)
    )
    assert resp.status_code == 201, resp.text
    return dict(resp.json())


async def say(
    client: AsyncClient, actor: Member, cid: str, content: str, reply: bool = True
) -> Any:
    return await client.post(
        url(actor, f"/me/ai/conversations/{cid}/messages"),
        json={"content": content, "request_reply": reply},
        headers=bearer(actor.token),
    )


async def member_account(client: AsyncClient, owner: Member, name: str) -> Member:
    return await member_login(client, owner, await member(client, owner, name))


def test_provider_configuration_without_api_keys() -> None:
    default = make_settings()
    assert default.ai_provider == "disabled"
    provider = build_provider(default)
    assert isinstance(provider, DisabledProvider) and provider.configured is False
    anthropic = build_provider(make_settings(ai_provider="anthropic"))
    assert isinstance(anthropic, AnthropicProvider) and anthropic.configured is False  # no key/SDK
    assert isinstance(build_provider(make_settings(ai_provider="fake")), FakeProvider)
    with pytest.raises(ValueError, match="AI_PROVIDER=fake"):
        make_settings(environment="production", ai_provider="fake", refresh_cookie_secure=True)
    with pytest.raises(ValueError, match="AI_DEFAULT_MODEL"):
        make_settings(ai_default_model="gpt-something")


async def test_anthropic_provider_reports_missing_sdk_or_key_clearly() -> None:
    from app.ai import providers
    from app.ai.providers import AiUnavailable, LlmMessage, LlmRequest

    request = LlmRequest(
        model="claude-opus-5-5",
        system="s",
        messages=[LlmMessage("user", "hi")],
        max_output_tokens=64,
    )
    no_sdk = AnthropicProvider(make_settings(ai_provider="anthropic", anthropic_api_key="test-key"))
    with mock.patch.object(providers, "_sdk", return_value=None):
        assert no_sdk.configured is False
        assert "'anthropic' Python package" in (no_sdk.unavailable_reason or "")
        with pytest.raises(AiUnavailable, match="not installed"):
            await no_sdk.complete(request)
    no_key = AnthropicProvider(make_settings(ai_provider="anthropic"))
    with mock.patch.object(providers, "_sdk", return_value=object()):
        assert (
            no_key.unavailable_reason == "The Anthropic provider needs ANTHROPIC_API_KEY to be set."
        )
        with pytest.raises(AiUnavailable, match="ANTHROPIC_API_KEY"):
            await no_key.complete(request)
    # The default provider never touches the SDK or a key.
    assert build_provider(make_settings()).configured is False


def test_cost_is_only_estimated_from_reported_tokens_and_configured_prices() -> None:
    priced = make_settings(
        ai_model_pricing={"claude-opus-5-5": {"input": "4.00", "output": "20.00"}}
    )
    full = LlmResult(
        text="x",
        provider="anthropic",
        model="claude-opus-5-5",
        input_tokens=1000,
        output_tokens=500,
    )
    assert estimate_cost(priced, full) == Decimal("0.014000")
    no_tokens = LlmResult(text="x", provider="anthropic", model="claude-opus-5-5")
    assert estimate_cost(priced, no_tokens) is None
    assert estimate_cost(make_settings(), full) is None  # no pricing configured


async def test_disabled_provider_and_consent_rules(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    me = await member_account(client, owner, "Asha")
    h = bearer(me.token)
    status = (await client.get(url(me, "/ai/status"), headers=h)).json()
    assert status["provider"] == "disabled" and status["replies_available"] is False
    assert "not medical" in status["disclaimer"]

    initial = (await client.get(url(me, "/me/ai/consent"), headers=h)).json()
    assert (
        initial["ai_enabled"],
        initial["personal_data_enabled"],
        initial["history_enabled"],
    ) == (False, False, False)
    refused = await client.post(url(me, "/me/ai/conversations"), json={}, headers=h)
    assert refused.status_code == 403 and error_code(refused) == "ai_consent_required"

    # Narrower consents cannot exist without the general one.
    forced = await consent(
        client, me, ai_enabled=False, personal_data_enabled=True, history_enabled=True
    )
    assert (forced["personal_data_enabled"], forced["history_enabled"]) == (False, False)

    await consent(client, me)
    temp = await new_conversation(client, me)
    assert temp["history_enabled"] is False and temp["expires_at"] is not None
    stored_only = await say(client, me, temp["id"], "Just a note", reply=False)
    assert stored_only.status_code == 201 and stored_only.json()["status"] == "no_reply"
    unavailable = await say(client, me, temp["id"], "Can you help?")
    assert unavailable.status_code == 503 and error_code(unavailable) == "ai_unavailable"

    await consent(client, me, history_enabled=True)
    kept = await new_conversation(client, me, title="Leg day ideas")
    assert kept["history_enabled"] is True and kept["expires_at"] is None
    # Withdrawing history consent deletes stored history (temporary chats expire on their own).
    withdrawn = await consent(client, me, history_enabled=False)
    assert withdrawn["withdrawn_at"] is not None
    listing = (await client.get(url(me, "/me/ai/conversations"), headers=h)).json()
    assert [c["id"] for c in listing["items"]] == [temp["id"]]
    audits = await db_scalar(
        "SELECT count(*) FROM audit_logs "
        "WHERE action = 'ai.consent_updated' AND actor_user_id = :u",
        u=me.user_id,
    )
    assert audits == 4


async def test_conversation_ownership_and_rls(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    rival = await create_owner(client, "bravo")
    asha = await member_account(client, owner, "Asha")
    bina = await member_account(client, owner, "Bina")
    await consent(client, asha, history_enabled=True)
    conv = await new_conversation(client, asha, title="Private")
    await say(client, asha, conv["id"], "My knee hurts after squats", reply=False)

    for intruder in (bina, owner):
        await consent(client, intruder)
        resp = await client.get(
            url(intruder, f"/me/ai/conversations/{conv['id']}"), headers=bearer(intruder.token)
        )
        assert resp.status_code == 404 and error_code(resp) == "ai_conversation_not_found"
        assert (await say(client, intruder, conv["id"], "hijack", reply=False)).status_code == 404
        assert (
            await client.delete(
                url(intruder, f"/me/ai/conversations/{conv['id']}"), headers=bearer(intruder.token)
            )
        ).status_code == 404
        listed = (
            await client.get(url(intruder, "/me/ai/conversations"), headers=bearer(intruder.token))
        ).json()
        assert listed["total"] == 0
    assert (
        await client.get(
            url(owner, f"/me/ai/conversations/{conv['id']}"), headers=bearer(rival.token)
        )
    ).status_code == 404

    # Database level: even the gym's runtime role only sees a user's own rows.
    engine = app_role_engine()
    async with engine.connect() as conn:
        for user_id, expected in ((bina.user_id, 0), (owner.user_id, 0), (asha.user_id, 1)):
            async with conn.begin():
                await conn.execute(
                    text(
                        "SELECT set_config('app.current_gym_id', :g, true), "
                        "set_config('app.current_user_id', :u, true)"
                    ),
                    {"g": owner.gym_id, "u": user_id},
                )
                assert await conn.scalar(text("SELECT count(*) FROM ai_conversations")) == expected
                assert await conn.scalar(text("SELECT count(*) FROM ai_messages")) == expected
                assert await conn.scalar(text("SELECT count(*) FROM ai_consents")) == 1
    await engine.dispose()


async def test_replies_usage_and_idempotency(make_api: ApiFactory) -> None:
    app, client = await fake_api(
        make_api, ai_model_pricing={"claude-opus-5-5": {"input": "4", "output": "20"}}
    )
    owner = await create_owner(client, "alpha")
    me = await member_account(client, owner, "Asha")
    await consent(client, me, history_enabled=True)
    conv = await new_conversation(client, me, feature="fitness_coach")
    sent = await say(client, me, conv["id"], "How many rest days do I need?")
    assert sent.status_code == 201 and sent.json()["status"] == "reply_pending"
    detail = (
        await client.get(url(me, f"/me/ai/conversations/{conv['id']}"), headers=bearer(me.token))
    ).json()
    user_msg, reply = detail["messages"]
    assert user_msg["status"] == "replied" and user_msg["ai_generated"] is False
    assert reply["ai_generated"] is True and reply["reply_to_id"] == user_msg["id"]
    assert reply["model"] == "claude-opus-5-5" and "AI-generated" in reply["disclaimer"]
    assert "rest days" in reply["content"]

    event = await db_scalar(
        "SELECT json_build_object('status', status, 'provider', provider, 'in', input_tokens, "
        "'out', output_tokens, 'cost', estimated_cost, 'pd', personal_data_used) "
        "FROM ai_usage_events WHERE conversation_id = :c",
        c=conv["id"],
    )
    # The fake provider reports no tokens, so nothing is invented - even with pricing configured.
    assert event == {
        "status": "succeeded",
        "provider": "fake",
        "in": None,
        "out": None,
        "cost": None,
        "pd": False,
    }
    audit = await db_scalar(
        "SELECT details FROM audit_logs WHERE action = 'ai.request' AND target_id = :c",
        c=conv["id"],
    )
    assert audit["feature"] == "fitness_coach" and "content" not in audit

    # A retried job does not create a second reply.
    await ai_generate_reply(
        app.state.settings,
        gym_id=uuid.UUID(owner.gym_id),
        user_id=uuid.UUID(me.user_id),
        message_id=uuid.UUID(user_msg["id"]),
        engine=app.state.engine,
    )
    assert await db_scalar("SELECT count(*) FROM ai_messages WHERE role = 'assistant'") == 1
    mine = (await client.get(url(me, "/me/ai/usage"), headers=bearer(me.token))).json()
    assert mine["requests_this_month"] == 1 and mine["monthly_user_limit"] == 200
    report = (await client.get(url(owner, "/ai/usage"), headers=bearer(owner.token))).json()
    assert report["requests_this_month"] == 1
    assert report["rows"][0]["requests"] == 1 and report["rows"][0]["input_tokens"] is None


async def test_limits_and_provider_failures(make_api: ApiFactory) -> None:
    app, client = await fake_api(make_api)
    owner = await create_owner(client, "alpha")
    me = await member_account(client, owner, "Asha")
    other = await member_account(client, owner, "Bina")
    for user in (me, other):
        await consent(client, user, history_enabled=True)
    conv = await new_conversation(client, me)
    limited = await client.patch(
        url(owner, "/ai/settings"),
        json={"monthly_user_limit": 1, "monthly_gym_limit": 2},
        headers=bearer(owner.token),
    )
    assert limited.status_code == 200 and limited.json()["monthly_user_limit"] == 1
    assert (await say(client, me, conv["id"], "first")).status_code == 201
    second = await say(client, me, conv["id"], "second")
    assert second.status_code == 429 and error_code(second) == "ai_limit_reached"
    assert await db_scalar("SELECT count(*) FROM ai_usage_events WHERE status = 'rejected'") == 1
    await client.patch(
        url(owner, "/ai/settings"), json={"monthly_user_limit": 10}, headers=bearer(owner.token)
    )
    other_conv = await new_conversation(client, other)
    assert (await say(client, other, other_conv["id"], "one")).status_code == 201
    gym_full = await say(client, other, other_conv["id"], "two")
    assert gym_full.status_code == 429 and "gym" in gym_full.json()["error"]["message"]

    # Provider errors: retryable ones keep the message pending; others mark it failed.
    await client.patch(
        url(owner, "/ai/settings"),
        json={"monthly_user_limit": 100, "monthly_gym_limit": 100},
        headers=bearer(owner.token),
    )
    calls: list[bool] = []

    class Flaky(FakeProvider):
        async def complete(self, request: Any) -> LlmResult:
            calls.append(True)
            raise AiProviderError("provider_timeout", "timeout", retryable=len(calls) == 1)

    app.state.ai_provider = Flaky()
    from app.services import ai as ai_service

    async def inline_flaky(gym_id: uuid.UUID, user_id: uuid.UUID, message_id: uuid.UUID) -> None:
        async with app.state.session_factory() as db:
            from app.db.session import set_rls_context

            await set_rls_context(db, gym_id=gym_id, user_id=user_id)
            with contextlib.suppress(AiProviderError):
                await ai_service.generate_reply(
                    db,
                    settings=app.state.settings,
                    provider=Flaky(),
                    gym_id=gym_id,
                    user_id=user_id,
                    message_id=message_id,
                )

    app.state.ai_dispatcher = inline_flaky
    pending = (await say(client, me, conv["id"], "retry me")).json()
    status_after = await db_scalar("SELECT status FROM ai_messages WHERE id = :m", m=pending["id"])
    assert status_after == "reply_pending"
    await inline_flaky(uuid.UUID(owner.gym_id), uuid.UUID(me.user_id), uuid.UUID(pending["id"]))
    assert (
        await db_scalar("SELECT status FROM ai_messages WHERE id = :m", m=pending["id"])
        == "reply_failed"
    )
    assert (
        await db_scalar(
            "SELECT count(*) FROM ai_usage_events WHERE error_code = 'provider_timeout'"
        )
        == 2
    )


async def test_authorization_validation_and_deletion(make_api: ApiFactory) -> None:
    _app, client = await fake_api(make_api)
    owner = await create_owner(client, "alpha")
    desk = await add_staff(client, owner, role="receptionist")
    trainer = await add_staff(client, owner, role="trainer")
    me = await member_account(client, owner, "Asha")
    for user in (desk, trainer, me):
        await consent(client, user, history_enabled=True)

    for actor in (desk, me, trainer):
        assert (
            await client.get(url(actor, "/ai/settings"), headers=bearer(actor.token))
        ).status_code == 403
        assert (
            await client.get(url(actor, "/ai/usage"), headers=bearer(actor.token))
        ).status_code == 403
    bad_model = await client.patch(
        url(owner, "/ai/settings"), json={"model": "unknown-model"}, headers=bearer(owner.token)
    )
    assert bad_model.status_code == 422 and error_code(bad_model) == "model_not_allowed"

    for feature, actor, status_code in (
        ("trainer_assistant", trainer, 201),
        ("trainer_assistant", me, 403),
        ("business_intelligence", owner, 403),  # owner has no consent yet
        ("business_intelligence", trainer, 403),
        ("nutrition", me, 201),
    ):
        resp = await client.post(
            url(actor, "/me/ai/conversations"),
            json={"feature": feature},
            headers=bearer(actor.token),
        )
        assert resp.status_code == status_code, (feature, actor.role, resp.text)
    for bad in ({"feature": "diagnosis"}, {"title": "x" * 121}, {"gym_id": owner.gym_id}):
        assert (
            await client.post(url(me, "/me/ai/conversations"), json=bad, headers=bearer(me.token))
        ).status_code == 422

    conv = await new_conversation(client, me)
    for content in ("   ", "a" * 8001, "bad\x07bell"):
        assert (await say(client, me, conv["id"], content, reply=False)).status_code == 422
    extra = await client.post(
        url(me, f"/me/ai/conversations/{conv['id']}/messages"),
        json={"content": "hi", "role": "assistant"},
        headers=bearer(me.token),
    )
    assert extra.status_code == 422  # clients cannot write assistant messages

    archived = await client.patch(
        url(me, f"/me/ai/conversations/{conv['id']}"),
        json={"status": "archived"},
        headers=bearer(me.token),
    )
    assert archived.json()["status"] == "archived"
    read_only = await say(client, me, conv["id"], "more", reply=False)
    assert read_only.status_code == 409 and error_code(read_only) == "ai_conversation_archived"
    assert (
        await client.delete(url(me, f"/me/ai/conversations/{conv['id']}"), headers=bearer(me.token))
    ).status_code == 204
    assert await db_scalar("SELECT count(*) FROM ai_conversations WHERE id = :c", c=conv["id"]) == 0
    assert (
        await client.delete(url(me, "/me/ai/data"), headers=bearer(me.token))
    ).status_code == 204
    assert (
        await db_scalar("SELECT count(*) FROM ai_conversations WHERE user_id = :u", u=me.user_id)
        == 0
    )


async def test_maintenance_purges_only_expired_temporary_conversations(
    make_api: ApiFactory,
) -> None:
    app, client = await fake_api(make_api)
    owner = await create_owner(client, "alpha")
    me = await member_account(client, owner, "Asha")
    await consent(client, me)
    temporary = await new_conversation(client, me)
    await say(client, me, temporary["id"], "short-lived", reply=False)
    await consent(client, me, history_enabled=True)
    kept = await new_conversation(client, me)
    await db_execute(
        "UPDATE ai_conversations SET expires_at = now() - interval '1 hour' WHERE id = :c",
        c=temporary["id"],
    )
    result = await ai_maintenance(app.state.settings, engine=app.state.engine)
    assert result[owner.gym_id] == {"conversations_purged": 1}
    assert await db_scalar("SELECT count(*) FROM ai_conversations WHERE id = :c", c=kept["id"]) == 1
    assert (
        await db_scalar(
            "SELECT count(*) FROM ai_messages WHERE conversation_id = :c", c=temporary["id"]
        )
        == 0
    )
