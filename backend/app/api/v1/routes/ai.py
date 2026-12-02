"""AI foundation API (Milestone 6, Stage 1): consent, conversations and messages (owner-only),
gym AI settings and usage reports (owners/managers), and provider status. No AI products yet.

The gym in the URL is only a selector - access comes from the caller's membership; RLS also
restricts AI conversations, messages and consents to their owner.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints

from app.ai.safety import AI_DISCLAIMER
from app.api.deps import (
    DbSession,
    PaginationDep,
    RateLimiterDep,
    RequestMetaDep,
    SettingsDep,
    require_permission,
)
from app.core.errors import UnprocessableError
from app.core.rbac import Permission
from app.models import AiConversation, AiConversationStatus, AiFeature, AiMessage
from app.schemas.common import Page, RequestSchema, error_responses
from app.services import ai as service
from app.services.tenancy import GymContext

AiUser = Annotated[GymContext, Depends(require_permission(Permission.AI_USE))]
AiAdmin = Annotated[GymContext, Depends(require_permission(Permission.AI_ADMIN))]

router = APIRouter(prefix="/gyms/{gym_id}", tags=["ai"])
ERRORS = error_responses(401, 403, 404, 409, 422, 429, 503)

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


# --- Schemas --------------------------------------------------------------------------------


class ConsentIn(RequestSchema):
    ai_enabled: bool = Field(description="Allow AI features at all.")
    personal_data_enabled: bool = Field(
        default=False, description="Allow future AI features to use your fitness data."
    )
    history_enabled: bool = Field(
        default=False, description="Keep conversations; otherwise they are deleted after a while."
    )


class ConsentOut(BaseModel):
    ai_enabled: bool
    personal_data_enabled: bool
    history_enabled: bool
    consented_at: datetime | None
    withdrawn_at: datetime | None
    temporary_retention_hours: int


class AiStatusOut(BaseModel):
    provider: str
    replies_available: bool
    gym_enabled: bool
    model: str
    disclaimer: str


class SettingsOut(BaseModel):
    enabled: bool
    model: str
    allowed_models: list[str]
    monthly_user_limit: int | None
    monthly_gym_limit: int | None
    provider: str
    provider_configured: bool


class SettingsIn(RequestSchema):
    enabled: bool | None = None
    model: str | None = Field(default=None, max_length=80, description="null = platform default")
    monthly_user_limit: int | None = Field(default=None, ge=1, le=1_000_000)
    monthly_gym_limit: int | None = Field(default=None, ge=1, le=10_000_000)


class ConversationIn(RequestSchema):
    feature: AiFeature = AiFeature.GENERAL
    title: Title | None = None


class ConversationOut(BaseModel):
    id: uuid.UUID
    feature: AiFeature
    title: str | None
    status: AiConversationStatus
    history_enabled: bool
    expires_at: datetime | None
    last_message_at: datetime | None
    created_at: datetime


class CitationOut(BaseModel):
    citation: int
    document_id: uuid.UUID
    title: str
    page: int | None
    section: str | None
    source: str


class MessageOut(BaseModel):
    id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    status: str
    ai_generated: bool
    reply_to_id: uuid.UUID | None
    model: str | None
    created_at: datetime
    disclaimer: str | None = Field(description="Present on AI-generated messages.")
    advice_type: Literal["general", "personalized"] | None = Field(
        default=None,
        description="AI replies only: personalized = used your fitness data (with consent).",
    )
    safety_level: str | None = Field(
        default=None, description="Fitness coach: ok, medical, unsafe or emergency."
    )
    citations: list[CitationOut] = Field(
        default_factory=list, description="Gym knowledge sources the reply cites as [n]."
    )


class ConversationDetailOut(ConversationOut):
    messages: list[MessageOut]


class MessageIn(RequestSchema):
    content: str = Field(min_length=1, max_length=service.MAX_MESSAGE_CHARS)
    request_reply: bool = True


class StatusIn(RequestSchema):
    status: AiConversationStatus


class MyUsageOut(BaseModel):
    period_start: datetime
    requests_this_month: int
    monthly_user_limit: int | None


class UsageRow(BaseModel):
    feature: str
    provider: str
    model: str | None
    status: str
    requests: int
    input_tokens: int | None
    output_tokens: int | None
    estimated_cost: Decimal | None = Field(description="USD; only when pricing is configured.")
    requests_with_token_counts: int


class GymUsageOut(BaseModel):
    date_from: date
    date_to: date
    requests_this_month: int
    monthly_gym_limit: int | None
    rows: list[UsageRow]


def conversation_out(c: AiConversation) -> ConversationOut:
    return ConversationOut(
        id=c.id,
        feature=AiFeature(c.feature),
        title=c.title,
        status=AiConversationStatus(c.status),
        history_enabled=c.history_enabled,
        expires_at=c.expires_at,
        last_message_at=c.last_message_at,
        created_at=c.created_at,
    )


def message_out(m: AiMessage) -> MessageOut:
    return MessageOut(
        id=m.id,
        role="assistant" if m.role == "assistant" else "user",
        content=m.content,
        status=m.status,
        ai_generated=m.ai_generated,
        reply_to_id=m.reply_to_id,
        model=m.model,
        created_at=m.created_at,
        disclaimer=AI_DISCLAIMER if m.ai_generated else None,
        advice_type=("personalized" if m.personalized else "general") if m.ai_generated else None,
        safety_level=(m.safety or {}).get("level"),
        citations=[CitationOut.model_validate(c) for c in m.citations or []],
    )


# --- Status, consent, own usage ---------------------------------------------------------------


@router.get(
    "/ai/status",
    response_model=AiStatusOut,
    responses=error_responses(401, 403, 404),
    summary="Whether AI replies are available in this gym",
)
async def ai_status(
    ctx: AiUser, db: DbSession, settings: SettingsDep, request: Request
) -> AiStatusOut:
    provider = request.app.state.ai_provider
    eff = await service.effective_settings(db, ctx.gym.id, settings)
    return AiStatusOut(
        provider=provider.name,
        replies_available=eff.enabled and provider.configured,
        gym_enabled=eff.enabled,
        model=eff.model,
        disclaimer=AI_DISCLAIMER,
    )


@router.get(
    "/me/ai/consent",
    response_model=ConsentOut,
    responses=error_responses(401, 403, 404),
    summary="My AI privacy choices (all off until I opt in)",
)
async def my_consent(ctx: AiUser, db: DbSession, settings: SettingsDep) -> ConsentOut:
    c = await service.get_consent(db, ctx)
    return ConsentOut(
        ai_enabled=c.ai_enabled,
        personal_data_enabled=c.personal_data_enabled,
        history_enabled=c.history_enabled,
        consented_at=c.consented_at,
        withdrawn_at=c.withdrawn_at,
        temporary_retention_hours=settings.ai_ephemeral_retention_hours,
    )


@router.put(
    "/me/ai/consent",
    response_model=ConsentOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Give or withdraw AI consent (withdrawing history deletes stored history)",
)
async def set_my_consent(
    payload: ConsentIn, ctx: AiUser, db: DbSession, settings: SettingsDep, meta: RequestMetaDep
) -> ConsentOut:
    await service.set_consent(
        db,
        ctx=ctx,
        ai_enabled=payload.ai_enabled,
        personal_data_enabled=payload.personal_data_enabled,
        history_enabled=payload.history_enabled,
        meta=meta,
    )
    return await my_consent(ctx, db, settings)


@router.get(
    "/me/ai/usage",
    response_model=MyUsageOut,
    responses=error_responses(401, 403, 404),
    summary="My AI requests this month and my limit",
)
async def my_usage(ctx: AiUser, db: DbSession, settings: SettingsDep) -> MyUsageOut:
    eff = await service.effective_settings(db, ctx.gym.id, settings)
    mine, _ = await service.usage_this_month(db, ctx.gym.id, ctx.user.id)
    return MyUsageOut(
        period_start=service.month_start(),
        requests_this_month=mine,
        monthly_user_limit=eff.monthly_user_limit,
    )


@router.delete(
    "/me/ai/data",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401, 403, 404),
    summary="Delete all my AI conversations",
)
async def delete_my_data(ctx: AiUser, db: DbSession, meta: RequestMetaDep) -> Response:
    await service.delete_all(db, ctx=ctx, meta=meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Conversations --------------------------------------------------------------------------


@router.post(
    "/me/ai/conversations",
    status_code=status.HTTP_201_CREATED,
    response_model=ConversationOut,
    responses=ERRORS,
    summary="Start an AI conversation (requires AI consent)",
)
async def create_conversation(
    payload: ConversationIn, ctx: AiUser, db: DbSession, settings: SettingsDep
) -> ConversationOut:
    c = await service.create_conversation(
        db, ctx=ctx, settings=settings, feature=payload.feature, title=payload.title
    )
    return conversation_out(c)


@router.get(
    "/me/ai/conversations",
    response_model=Page[ConversationOut],
    responses=error_responses(401, 403, 404, 422),
    summary="My AI conversations",
)
async def list_conversations(
    ctx: AiUser,
    db: DbSession,
    page: PaginationDep,
    status_filter: Annotated[AiConversationStatus | None, Query(alias="status")] = None,
) -> Page[ConversationOut]:
    rows, total = await service.list_conversations(
        db,
        ctx=ctx,
        status=status_filter.value if status_filter else None,
        limit=page.limit,
        offset=page.offset,
    )
    return Page[ConversationOut](
        items=[conversation_out(c) for c in rows], total=total, limit=page.limit, offset=page.offset
    )


@router.get(
    "/me/ai/conversations/{conversation_id}",
    response_model=ConversationDetailOut,
    responses=error_responses(401, 403, 404),
    summary="One of my conversations with messages",
)
async def get_conversation(
    conversation_id: uuid.UUID, ctx: AiUser, db: DbSession
) -> ConversationDetailOut:
    c = await service.get_conversation(
        db, gym_id=ctx.gym.id, user_id=ctx.user.id, conversation_id=conversation_id
    )
    msgs = await service.messages_of(db, c.id)
    return ConversationDetailOut(
        **conversation_out(c).model_dump(), messages=[message_out(m) for m in msgs]
    )


@router.patch(
    "/me/ai/conversations/{conversation_id}",
    response_model=ConversationOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Archive or reopen a conversation",
)
async def set_conversation_status(
    conversation_id: uuid.UUID, payload: StatusIn, ctx: AiUser, db: DbSession
) -> ConversationOut:
    c = await service.set_status(
        db, ctx=ctx, conversation_id=conversation_id, status=payload.status
    )
    return conversation_out(c)


@router.delete(
    "/me/ai/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401, 403, 404),
    summary="Delete a conversation and its messages",
)
async def delete_conversation(
    conversation_id: uuid.UUID, ctx: AiUser, db: DbSession, meta: RequestMetaDep
) -> Response:
    await service.delete_conversation(db, ctx=ctx, conversation_id=conversation_id, meta=meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/me/ai/conversations/{conversation_id}/messages",
    status_code=status.HTTP_201_CREATED,
    response_model=MessageOut,
    responses=ERRORS,
    summary="Add my message; optionally queue an AI reply (generated in the background)",
)
async def add_message(
    conversation_id: uuid.UUID,
    payload: MessageIn,
    ctx: AiUser,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    request: Request,
) -> MessageOut:
    if payload.request_reply:
        await limiter.hit("ai-request", str(ctx.user.id), settings.rate_limit("ai_request"))
    message = await service.add_user_message(
        db,
        ctx=ctx,
        settings=settings,
        provider=request.app.state.ai_provider,
        conversation_id=conversation_id,
        content=payload.content,
        request_reply=payload.request_reply,
    )
    if message.status == "reply_pending":
        await request.app.state.ai_dispatcher(ctx.gym.id, ctx.user.id, message.id)
    return message_out(message)


# --- Gym administration (owners/managers) ---------------------------------------------------


async def _settings_out(
    db: DbSession, ctx: GymContext, settings: SettingsDep, request: Request
) -> SettingsOut:
    eff = await service.effective_settings(db, ctx.gym.id, settings)
    provider = request.app.state.ai_provider
    return SettingsOut(
        enabled=eff.enabled,
        model=eff.model,
        allowed_models=settings.ai_allowed_models,
        monthly_user_limit=eff.monthly_user_limit,
        monthly_gym_limit=eff.monthly_gym_limit,
        provider=provider.name,
        provider_configured=provider.configured,
    )


@router.get(
    "/ai/settings",
    response_model=SettingsOut,
    responses=error_responses(401, 403, 404),
    summary="Gym AI settings (owners/managers)",
)
async def get_settings(
    ctx: AiAdmin, db: DbSession, settings: SettingsDep, request: Request
) -> SettingsOut:
    return await _settings_out(db, ctx, settings, request)


@router.patch(
    "/ai/settings",
    response_model=SettingsOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Change gym AI settings (switch, model, monthly limits)",
)
async def update_settings(
    payload: SettingsIn,
    ctx: AiAdmin,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
    meta: RequestMetaDep,
) -> SettingsOut:
    await service.update_gym_settings(
        db, ctx=ctx, settings=settings, changes=payload.model_dump(exclude_unset=True), meta=meta
    )
    return await _settings_out(db, ctx, settings, request)


@router.get(
    "/ai/usage",
    response_model=GymUsageOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Gym AI usage by feature/model (no message content)",
)
async def gym_usage(
    ctx: AiAdmin,
    db: DbSession,
    settings: SettingsDep,
    date_from: date | None = None,
    date_to: date | None = None,
) -> GymUsageOut:
    start = date_from or service.month_start().date()
    end = date_to or start + timedelta(days=31)
    if end < start or (end - start).days > 366:
        raise UnprocessableError("Choose a range of at most one year.", code="invalid_range")
    rows = await service.gym_usage_summary(
        db,
        gym_id=ctx.gym.id,
        since=datetime.combine(start, time.min, UTC),
        until=datetime.combine(end + timedelta(days=1), time.min, UTC),
    )
    eff = await service.effective_settings(db, ctx.gym.id, settings)
    _, gym_total = await service.usage_this_month(db, ctx.gym.id, ctx.user.id)
    return GymUsageOut(
        date_from=start,
        date_to=end,
        requests_this_month=gym_total,
        monthly_gym_limit=eff.monthly_gym_limit,
        rows=[UsageRow(**r) for r in rows],
    )
