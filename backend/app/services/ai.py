"""AI foundation service (Milestone 6): consent, gym AI settings, conversations, messages,
usage tracking, limits, reply generation and maintenance.

Security & privacy
* The gym and user always come from the authenticated membership (GymContext); RLS limits
  AI conversations/messages/consents to their owner, so staff never see members' chats.
* Nothing works without the user's opt-in AI consent. Without history consent a conversation
  is temporary (expires and is purged). Withdrawing history consent deletes stored history.
* Only conversation text is sent to the provider, except for the fitness coach (Stage 3,
  app.services.coach), which adds approved gym knowledge and - only with personal-data
  consent - a few aggregate facts from the member's own records (`personal_data_used`).
* Every request is checked against per-user and per-gym monthly limits and the rate limiter,
  is recorded as a usage event (no content) and audited as `ai.request` (no content).
* Token counts and costs are stored only as reported/configured - never estimated otherwise.
"""

from __future__ import annotations

import logging
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.coach import (
    MEDICAL_NOTICE,
    UNSAFE_OUTPUT_REPLY,
    cited_sources,
    reply_is_unsafe,
    screen_message,
)
from app.ai.nutrition import (
    canned_nutrition_reply,
    finalize_nutrition_reply,
    screen_nutrition,
)
from app.ai.providers import (
    AiProviderError,
    LlmMessage,
    LlmProvider,
    LlmRequest,
    LlmResult,
)
from app.ai.safety import system_prompt
from app.core.config import Settings
from app.core.context import RequestMeta
from app.core.errors import (
    AppError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.rbac import GymRole
from app.db.base import utcnow
from app.models import (
    AiConsent,
    AiConversation,
    AiConversationStatus,
    AiFeature,
    AiGymSettings,
    AiMessage,
    AiMessageRole,
    AiMessageStatus,
    AiUsageEvent,
    AiUsageStatus,
    AuditAction,
)
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext

GUIDED_FEATURES = (
    AiFeature.FITNESS_COACH,
    AiFeature.NUTRITION,
    AiFeature.TRAINER_ASSISTANT,
    AiFeature.BUSINESS_INTELLIGENCE,
)
BUSINESS_NOTICE = (
    "Figures come from your gym's aggregated records; anything described as an estimate is a "
    "projection, not a guarantee. Check the Business insights dashboard for the source data."
)

if TYPE_CHECKING:
    from app.services.coach import CoachContext

logger = logging.getLogger(__name__)

MAX_MESSAGE_CHARS = 8000
STAFF_ONLY: dict[AiFeature, frozenset[GymRole]] = {
    AiFeature.TRAINER_ASSISTANT: frozenset({GymRole.OWNER, GymRole.MANAGER, GymRole.TRAINER}),
    AiFeature.BUSINESS_INTELLIGENCE: frozenset({GymRole.OWNER, GymRole.MANAGER}),
}


class AiLimitReached(AppError):
    status_code = 429
    code = "ai_limit_reached"


class AiNotAvailable(AppError):
    status_code = 503
    code = "ai_unavailable"


def clean_content(value: str) -> str:
    """Trim, keep newlines/tabs, reject other control characters."""
    value = value.strip()
    if not value:
        raise UnprocessableError("The message is empty.", code="empty_message")
    if len(value) > MAX_MESSAGE_CHARS:
        raise UnprocessableError(
            f"Messages can be at most {MAX_MESSAGE_CHARS} characters.", code="message_too_long"
        )
    if any(unicodedata.category(ch) == "Cc" and ch not in "\n\t" for ch in value):
        raise UnprocessableError("The message contains control characters.", code="invalid_text")
    return value


# --- Consent --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ConsentState:
    ai_enabled: bool = False
    personal_data_enabled: bool = False
    history_enabled: bool = False
    consented_at: datetime | None = None
    withdrawn_at: datetime | None = None


async def get_consent(db: AsyncSession, ctx: GymContext) -> ConsentState:
    row = await db.get(AiConsent, (ctx.gym.id, ctx.user.id))
    if row is None:
        return ConsentState()
    return ConsentState(
        row.ai_enabled,
        row.personal_data_enabled,
        row.history_enabled,
        row.consented_at,
        row.withdrawn_at,
    )


async def set_consent(
    db: AsyncSession,
    *,
    ctx: GymContext,
    ai_enabled: bool,
    personal_data_enabled: bool,
    history_enabled: bool,
    meta: RequestMeta,
) -> ConsentState:
    # The narrower consents depend on the general one.
    personal_data_enabled = personal_data_enabled and ai_enabled
    history_enabled = history_enabled and ai_enabled
    row = await db.get(AiConsent, (ctx.gym.id, ctx.user.id))
    previous = (
        ConsentState()
        if row is None
        else ConsentState(row.ai_enabled, row.personal_data_enabled, row.history_enabled)
    )
    now = utcnow()
    if row is None:
        row = AiConsent(gym_id=ctx.gym.id, user_id=ctx.user.id)
        db.add(row)
    row.ai_enabled = ai_enabled
    row.personal_data_enabled = personal_data_enabled
    row.history_enabled = history_enabled
    if ai_enabled and not previous.ai_enabled:
        row.consented_at = now
    withdrawn = (
        (previous.ai_enabled and not ai_enabled)
        or (previous.history_enabled and not history_enabled)
        or (previous.personal_data_enabled and not personal_data_enabled)
    )
    if withdrawn:
        row.withdrawn_at = now
    deleted = 0
    if previous.history_enabled and not history_enabled:
        # Withdrawing history consent deletes the stored history (temporary chats expire).
        result = await db.execute(
            delete(AiConversation).where(
                AiConversation.gym_id == ctx.gym.id,
                AiConversation.user_id == ctx.user.id,
                AiConversation.history_enabled.is_(True),
            )
        )
        deleted = int(getattr(result, "rowcount", 0) or 0)
    record_audit_event(
        db,
        action=AuditAction.AI_CONSENT_UPDATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="user",
        target_id=ctx.user.id,
        details={
            "ai_enabled": ai_enabled,
            "personal_data_enabled": personal_data_enabled,
            "history_enabled": history_enabled,
            "conversations_deleted": deleted,
        },
    )
    await db.commit()
    return await get_consent(db, ctx)


def require_consent(consent: ConsentState) -> None:
    if not consent.ai_enabled:
        raise PermissionDeniedError(
            "Turn on AI features in your AI privacy settings first.", code="ai_consent_required"
        )


# --- Gym settings & limits ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EffectiveSettings:
    enabled: bool
    model: str
    monthly_user_limit: int | None
    monthly_gym_limit: int | None
    custom_model: bool
    custom_limits: bool


async def effective_settings(
    db: AsyncSession, gym_id: uuid.UUID, settings: Settings
) -> EffectiveSettings:
    row = await db.get(AiGymSettings, gym_id)
    model = row.model if row and row.model in settings.ai_allowed_models else None
    return EffectiveSettings(
        enabled=row.enabled if row else True,
        model=model or settings.ai_default_model,
        monthly_user_limit=(
            row.monthly_user_limit
            if row and row.monthly_user_limit
            else settings.ai_default_monthly_user_limit
        ),
        monthly_gym_limit=(
            row.monthly_gym_limit
            if row and row.monthly_gym_limit
            else settings.ai_default_monthly_gym_limit
        ),
        custom_model=bool(row and row.model),
        custom_limits=bool(row and (row.monthly_user_limit or row.monthly_gym_limit)),
    )


async def update_gym_settings(
    db: AsyncSession,
    *,
    ctx: GymContext,
    settings: Settings,
    changes: dict[str, Any],
    meta: RequestMeta,
) -> EffectiveSettings:
    if (
        "model" in changes
        and changes["model"] is not None
        and (changes["model"] not in settings.ai_allowed_models)
    ):
        raise UnprocessableError(
            "That model is not available. Choose one of: " + ", ".join(settings.ai_allowed_models),
            code="model_not_allowed",
        )
    row = await db.get(AiGymSettings, ctx.gym.id)
    if row is None:
        row = AiGymSettings(gym_id=ctx.gym.id)
        db.add(row)
    for field in ("enabled", "model", "monthly_user_limit", "monthly_gym_limit"):
        if field in changes:
            setattr(row, field, changes[field])
    row.updated_by_user_id = ctx.user.id
    row.updated_at = utcnow()
    record_audit_event(
        db,
        action=AuditAction.AI_SETTINGS_UPDATED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="gym",
        target_id=ctx.gym.id,
        details={k: changes[k] for k in sorted(changes)},
    )
    await db.commit()
    return await effective_settings(db, ctx.gym.id, settings)


def month_start(now: datetime | None = None) -> datetime:
    now = now or utcnow()
    return datetime(now.year, now.month, 1, tzinfo=UTC)


async def usage_this_month(
    db: AsyncSession, gym_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[int, int]:
    """(this user's, the whole gym's) successful requests this calendar month (UTC)."""
    since = month_start()
    mine = await db.scalar(
        select(func.count()).where(
            AiUsageEvent.gym_id == gym_id,
            AiUsageEvent.user_id == user_id,
            AiUsageEvent.status == AiUsageStatus.SUCCEEDED.value,
            AiUsageEvent.created_at >= since,
        )
    )
    gym_total = await db.scalar(text("SELECT app_ai_gym_usage_count(:since)"), {"since": since})
    return int(mine or 0), int(gym_total or 0)


async def check_limits(
    db: AsyncSession, gym_id: uuid.UUID, user_id: uuid.UUID, eff: EffectiveSettings
) -> None:
    mine, gym_total = await usage_this_month(db, gym_id, user_id)
    if eff.monthly_user_limit is not None and mine >= eff.monthly_user_limit:
        raise AiLimitReached("You have reached your monthly AI request limit.")
    if eff.monthly_gym_limit is not None and gym_total >= eff.monthly_gym_limit:
        raise AiLimitReached("This gym has reached its monthly AI request limit.")


def estimate_cost(settings: Settings, result: LlmResult) -> Decimal | None:
    prices = settings.ai_model_pricing.get(result.model)
    if not prices or result.input_tokens is None or result.output_tokens is None:
        return None
    if "input" not in prices or "output" not in prices:
        return None
    cost = (
        Decimal(result.input_tokens) * prices["input"]
        + Decimal(result.output_tokens) * prices["output"]
    ) / Decimal(1_000_000)
    return cost.quantize(Decimal("0.000001"))


def record_usage(
    db: AsyncSession,
    *,
    gym_id: uuid.UUID,
    user_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
    feature: str,
    provider: str,
    model: str | None,
    status: AiUsageStatus,
    error_code: str | None = None,
    result: LlmResult | None = None,
    cost: Decimal | None = None,
    personal_data_used: bool = False,
) -> AiUsageEvent:
    event = AiUsageEvent(
        id=uuid.uuid4(),
        gym_id=gym_id,
        user_id=user_id,
        conversation_id=conversation_id,
        feature=feature,
        provider=provider,
        model=model,
        status=status.value,
        error_code=error_code,
        input_tokens=result.input_tokens if result else None,
        output_tokens=result.output_tokens if result else None,
        estimated_cost=cost,
        cost_currency="USD" if cost is not None else None,
        latency_ms=result.latency_ms if result else None,
        personal_data_used=personal_data_used,
        created_at=utcnow(),
    )
    db.add(event)
    return event


# --- Conversations --------------------------------------------------------------------------


def _visible(ctx_gym: uuid.UUID, user_id: uuid.UUID) -> list[Any]:
    now = utcnow()
    return [
        AiConversation.gym_id == ctx_gym,
        AiConversation.user_id == user_id,
        (AiConversation.expires_at.is_(None)) | (AiConversation.expires_at > now),
    ]


def require_feature(ctx: GymContext, feature: AiFeature) -> None:
    allowed = STAFF_ONLY.get(feature)
    if allowed is not None and ctx.role not in allowed:
        raise PermissionDeniedError(
            "This AI feature is not available for your role.", code="ai_feature_not_allowed"
        )


async def create_conversation(
    db: AsyncSession,
    *,
    ctx: GymContext,
    settings: Settings,
    feature: AiFeature,
    title: str | None,
) -> AiConversation:
    require_feature(ctx, feature)
    consent = await get_consent(db, ctx)
    require_consent(consent)
    eff = await effective_settings(db, ctx.gym.id, settings)
    if not eff.enabled:
        raise AiNotAvailable("AI features are turned off for this gym.")
    now = utcnow()
    conversation = AiConversation(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        user_id=ctx.user.id,
        feature=feature.value,
        title=title,
        status=AiConversationStatus.ACTIVE.value,
        history_enabled=consent.history_enabled,
        expires_at=None
        if consent.history_enabled
        else now + timedelta(hours=settings.ai_ephemeral_retention_hours),
    )
    db.add(conversation)
    await db.commit()
    return conversation


async def list_conversations(
    db: AsyncSession, *, ctx: GymContext, status: str | None, limit: int, offset: int
) -> tuple[list[AiConversation], int]:
    conditions = _visible(ctx.gym.id, ctx.user.id)
    if status:
        conditions.append(AiConversation.status == status)
    total = await db.scalar(select(func.count()).select_from(AiConversation).where(*conditions))
    rows = await db.scalars(
        select(AiConversation)
        .where(*conditions)
        .order_by(AiConversation.updated_at.desc(), AiConversation.id)
        .limit(limit)
        .offset(offset)
    )
    return list(rows), int(total or 0)


async def get_conversation(
    db: AsyncSession,
    *,
    gym_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    for_update: bool = False,
) -> AiConversation:
    stmt = select(AiConversation).where(
        AiConversation.id == conversation_id, *_visible(gym_id, user_id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    conversation = await db.scalar(stmt)
    if conversation is None:
        raise NotFoundError("Conversation not found.", code="ai_conversation_not_found")
    return conversation


async def messages_of(db: AsyncSession, conversation_id: uuid.UUID) -> list[AiMessage]:
    return list(
        await db.scalars(
            select(AiMessage)
            .where(AiMessage.conversation_id == conversation_id)
            .order_by(AiMessage.created_at, AiMessage.id)
        )
    )


async def set_status(
    db: AsyncSession, *, ctx: GymContext, conversation_id: uuid.UUID, status: AiConversationStatus
) -> AiConversation:
    conversation = await get_conversation(
        db, gym_id=ctx.gym.id, user_id=ctx.user.id, conversation_id=conversation_id, for_update=True
    )
    conversation.status = status.value
    await db.commit()
    return conversation


async def delete_conversation(
    db: AsyncSession, *, ctx: GymContext, conversation_id: uuid.UUID, meta: RequestMeta
) -> None:
    conversation = await get_conversation(
        db, gym_id=ctx.gym.id, user_id=ctx.user.id, conversation_id=conversation_id
    )
    await db.delete(conversation)  # messages cascade; usage events keep no content
    record_audit_event(
        db,
        action=AuditAction.AI_CONVERSATION_DELETED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="ai_conversation",
        target_id=conversation.id,
    )
    await db.commit()


async def delete_all(db: AsyncSession, *, ctx: GymContext, meta: RequestMeta) -> int:
    result = await db.execute(
        delete(AiConversation).where(
            AiConversation.gym_id == ctx.gym.id, AiConversation.user_id == ctx.user.id
        )
    )
    count = int(getattr(result, "rowcount", 0) or 0)
    record_audit_event(
        db,
        action=AuditAction.AI_DATA_DELETED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="user",
        target_id=ctx.user.id,
        details={"conversations_deleted": count},
    )
    await db.commit()
    return count


# --- Messages & replies ---------------------------------------------------------------------


async def add_user_message(
    db: AsyncSession,
    *,
    ctx: GymContext,
    settings: Settings,
    provider: LlmProvider,
    conversation_id: uuid.UUID,
    content: str,
    request_reply: bool,
) -> AiMessage:
    content = clean_content(content)
    consent = await get_consent(db, ctx)
    require_consent(consent)
    conversation = await get_conversation(
        db, gym_id=ctx.gym.id, user_id=ctx.user.id, conversation_id=conversation_id, for_update=True
    )
    if conversation.status != AiConversationStatus.ACTIVE.value:
        raise ConflictError(
            "Archived conversations are read-only.", code="ai_conversation_archived"
        )
    status = AiMessageStatus.NO_REPLY
    if request_reply:
        eff = await effective_settings(db, ctx.gym.id, settings)
        if not eff.enabled or not provider.configured:
            raise AiNotAvailable(
                "AI replies are not available right now."
                if eff.enabled
                else "AI features are turned off for this gym."
            )
        try:
            await check_limits(db, ctx.gym.id, ctx.user.id, eff)
        except AiLimitReached:
            record_usage(
                db,
                gym_id=ctx.gym.id,
                user_id=ctx.user.id,
                conversation_id=conversation.id,
                feature=conversation.feature,
                provider=provider.name,
                model=eff.model,
                status=AiUsageStatus.REJECTED,
                error_code="ai_limit_reached",
            )
            await db.commit()
            raise
        status = AiMessageStatus.REPLY_PENDING
    now = utcnow()
    message = AiMessage(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        conversation_id=conversation.id,
        user_id=ctx.user.id,
        role=AiMessageRole.USER.value,
        content=content,
        status=status.value,
        ai_generated=False,
        created_at=now,
    )
    db.add(message)
    conversation.last_message_at = now
    conversation.updated_at = now
    if conversation.title is None:
        conversation.title = " ".join(content.split())[:60]
    await db.commit()
    return message


async def generate_reply(
    db: AsyncSession,
    *,
    settings: Settings,
    provider: LlmProvider,
    gym_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    embedder: Any = None,
    store: Any = None,
) -> AiMessage | None:
    """Create the assistant reply to one user message. Idempotent: a retried job finds the
    existing reply (unique reply_to_id) and returns it. The caller sets the RLS context to
    this gym and user. Returns None when the message no longer needs a reply."""
    message = await db.scalar(
        select(AiMessage)
        .where(AiMessage.id == message_id, AiMessage.gym_id == gym_id, AiMessage.user_id == user_id)
        .with_for_update()
    )
    if message is None or message.role != AiMessageRole.USER.value:
        return None
    existing = await db.scalar(select(AiMessage).where(AiMessage.reply_to_id == message.id))
    if existing is not None:
        return existing
    if message.status != AiMessageStatus.REPLY_PENDING.value:
        return None
    conversation = await db.get(AiConversation, message.conversation_id)
    if conversation is None:
        return None
    feature = AiFeature(conversation.feature)
    consent = await db.get(AiConsent, (gym_id, user_id))
    eff = await effective_settings(db, gym_id, settings)

    def fail(code: str, status: AiUsageStatus, result: LlmResult | None = None) -> None:
        message.status = AiMessageStatus.REPLY_FAILED.value
        record_usage(
            db,
            gym_id=gym_id,
            user_id=user_id,
            conversation_id=conversation.id,
            feature=feature.value,
            provider=provider.name,
            model=eff.model,
            status=status,
            error_code=code,
            result=result,
        )

    if consent is None or not consent.ai_enabled:
        fail("ai_consent_required", AiUsageStatus.REJECTED)
        await db.commit()
        return None
    if not eff.enabled or not provider.configured:
        fail("ai_unavailable", AiUsageStatus.REJECTED)
        await db.commit()
        return None
    try:
        await check_limits(db, gym_id, user_id, eff)
    except AiLimitReached:
        fail("ai_limit_reached", AiUsageStatus.REJECTED)
        await db.commit()
        return None

    system = system_prompt(feature)
    coach: CoachContext | None = None
    level: str | None = None
    if feature in GUIDED_FEATURES:
        from app.services.coach import build_coach_context  # local import: avoids an import cycle

        # Stages 3/6: safety screening first; emergencies and unsafe requests never reach the
        # model and get a fixed, safe reply.
        canned: str | None
        if feature == AiFeature.NUTRITION:
            level = screen_nutrition(message.content)
            canned = canned_nutrition_reply(level)
        elif feature == AiFeature.BUSINESS_INTELLIGENCE:
            level, canned = "ok", None  # business questions: no health screening needed
        else:
            assessment = screen_message(message.content)
            level = assessment.level
            canned = assessment.canned_reply
        if canned is not None:
            reply = _store_reply(
                db,
                conversation=conversation,
                message=message,
                content=canned,
                provider=SAFETY_PROVIDER,
                model=None,
                safety={"level": level},
            )
            record_usage(
                db,
                gym_id=gym_id,
                user_id=user_id,
                conversation_id=conversation.id,
                feature=feature.value,
                provider=SAFETY_PROVIDER,
                model=None,
                status=AiUsageStatus.REJECTED,
                error_code=f"safety_{level}",
            )
            _audit_request(db, conversation, feature, SAFETY_PROVIDER, None, False, level)
            await db.commit()
            return reply
        coach = await build_coach_context(
            db,
            settings=settings,
            gym_id=gym_id,
            user_id=user_id,
            consent=consent,
            question=message.content,
            level=level,
            embedder=embedder,
            store=store,
            feature=feature,
        )
        if coach is None:
            fail("membership_inactive", AiUsageStatus.REJECTED)
            await db.commit()
            return None
        system = coach.system

    history = (await messages_of(db, conversation.id))[-settings.ai_context_messages :]
    request = LlmRequest(
        model=eff.model,
        system=system,
        messages=[
            LlmMessage(role="assistant" if m.role == "assistant" else "user", content=m.content)
            for m in history
            if m.status != AiMessageStatus.REPLY_FAILED.value or m.id == message.id
        ],
        max_output_tokens=settings.ai_max_output_tokens,
    )
    try:
        result = await provider.complete(request)
    except AiProviderError as exc:
        logger.warning("AI request failed: %s", exc.code)  # never log content or keys
        if exc.retryable:  # keep the message pending so the retried job can answer it
            record_usage(
                db,
                gym_id=gym_id,
                user_id=user_id,
                conversation_id=conversation.id,
                feature=feature.value,
                provider=provider.name,
                model=eff.model,
                status=AiUsageStatus.FAILED,
                error_code=exc.code,
            )
            await db.commit()
            raise
        fail(exc.code, AiUsageStatus.FAILED)
        await db.commit()
        return None
    if result.refused or not result.text.strip():
        fail("provider_refused" if result.refused else "empty_reply", AiUsageStatus.FAILED, result)
        await db.commit()
        return None
    content = result.text.strip()
    citations: list[dict[str, Any]] = []
    safety: dict[str, Any] = {}
    personalized = False
    if coach is not None:
        safety = {"level": level, "knowledge": coach.knowledge_status}
        # Post-generation check: never show a reply that recommends something unsafe.
        body = content
        if feature == AiFeature.NUTRITION:
            content, replaced = finalize_nutrition_reply(body, level or "ok")
        elif feature == AiFeature.BUSINESS_INTELLIGENCE:
            replaced = False
            content = f"{body}\n\n{BUSINESS_NOTICE}"
        else:
            replaced = reply_is_unsafe(body)
            content = UNSAFE_OUTPUT_REPLY if replaced else body
            if level == "medical":  # the professional-help notice is always kept
                content = f"{content}\n\n{MEDICAL_NOTICE}"
        if replaced:
            safety["reply_replaced"] = True
        else:
            citations = cited_sources(body, coach.passages)
            personalized = coach.personalized
    reply = _store_reply(
        db,
        conversation=conversation,
        message=message,
        content=content,
        provider=result.provider,
        model=result.model,
        safety=safety,
        citations=citations,
        personalized=personalized,
    )
    record_usage(
        db,
        gym_id=gym_id,
        user_id=user_id,
        conversation_id=conversation.id,
        feature=feature.value,
        provider=result.provider,
        model=result.model,
        status=AiUsageStatus.SUCCEEDED,
        result=result,
        cost=estimate_cost(settings, result),
        personal_data_used=personalized,
    )
    _audit_request(db, conversation, feature, result.provider, result.model, personalized, level)
    await db.commit()
    return reply


SAFETY_PROVIDER = "gymnexus-safety"  # fixed safety replies (no model call)


def _store_reply(
    db: AsyncSession,
    *,
    conversation: AiConversation,
    message: AiMessage,
    content: str,
    provider: str,
    model: str | None,
    safety: dict[str, Any],
    citations: list[dict[str, Any]] | None = None,
    personalized: bool = False,
) -> AiMessage:
    now = utcnow()
    reply = AiMessage(
        id=uuid.uuid4(),
        gym_id=conversation.gym_id,
        conversation_id=conversation.id,
        user_id=message.user_id,
        role=AiMessageRole.ASSISTANT.value,
        content=content[:20000],
        status=AiMessageStatus.COMPLETED.value,
        ai_generated=True,
        reply_to_id=message.id,
        provider=provider,
        model=model,
        safety=safety,
        citations=citations or [],
        personalized=personalized,
        created_at=now,
    )
    db.add(reply)
    message.status = AiMessageStatus.REPLIED.value
    conversation.last_message_at = now
    conversation.updated_at = now
    return reply


def _audit_request(
    db: AsyncSession,
    conversation: AiConversation,
    feature: AiFeature,
    provider: str,
    model: str | None,
    personal_data_used: bool,
    safety_level: str | None,
) -> None:
    details: dict[str, Any] = {
        "feature": feature.value,
        "provider": provider,
        "model": model,
        "personal_data_used": personal_data_used,
    }
    if safety_level is not None:
        details["safety_level"] = safety_level
    record_audit_event(
        db,
        action=AuditAction.AI_REQUEST,
        actor_user_id=conversation.user_id,
        gym_id=conversation.gym_id,
        target_type="ai_conversation",
        target_id=conversation.id,
        details=details,
    )


async def purge_expired(db: AsyncSession) -> int:
    """Delete this gym's expired temporary conversations (RLS context = the gym)."""
    count = await db.scalar(text("SELECT app_ai_purge_expired_conversations()"))
    await db.commit()
    return int(count or 0)


# --- Usage reports --------------------------------------------------------------------------


async def gym_usage_summary(
    db: AsyncSession, *, gym_id: uuid.UUID, since: datetime, until: datetime
) -> list[dict[str, Any]]:
    rows = await db.execute(
        select(
            AiUsageEvent.feature,
            AiUsageEvent.provider,
            AiUsageEvent.model,
            AiUsageEvent.status,
            func.count(),
            func.sum(AiUsageEvent.input_tokens),
            func.sum(AiUsageEvent.output_tokens),
            func.sum(AiUsageEvent.estimated_cost),
            func.count(AiUsageEvent.input_tokens),
        )
        .where(
            AiUsageEvent.gym_id == gym_id,
            AiUsageEvent.created_at >= since,
            AiUsageEvent.created_at < until,
        )
        .group_by(
            AiUsageEvent.feature, AiUsageEvent.provider, AiUsageEvent.model, AiUsageEvent.status
        )
        .order_by(AiUsageEvent.feature, AiUsageEvent.status)
    )
    return [
        {
            "feature": feature,
            "provider": provider,
            "model": model,
            "status": status,
            "requests": int(count),
            "input_tokens": int(inp) if inp is not None else None,
            "output_tokens": int(out) if out is not None else None,
            "estimated_cost": cost,
            "requests_with_token_counts": int(counted),
        }
        for feature, provider, model, status, count, inp, out, cost, counted in rows
    ]
