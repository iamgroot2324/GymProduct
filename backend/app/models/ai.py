"""AI foundation (Milestone 6): consent, gym AI settings, conversations, messages and usage.

Privacy model
* AI use is personal: a user's consent, conversations and messages are visible only to that
  user (RLS: gym AND user = app_current_user_id(), migration 0006) - staff never see members'
  AI conversations through the database or the API.
* Consent is opt-in and split in three: AI features at all, use of personal fitness data, and
  keeping conversation history. No row = no consent.
* Usage events carry no message content; they record feature, provider/model, token counts as
  reported by the provider (NULL when unknown) and a cost estimate only when pricing is
  configured - values are never invented.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    false,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow


def _in(enum: type[StrEnum]) -> str:
    return ", ".join(f"'{item.value}'" for item in enum)


class AiFeature(StrEnum):
    GENERAL = "general"
    FITNESS_COACH = "fitness_coach"
    WORKOUT_RECOMMENDATION = "workout_recommendation"
    PROGRESS_PREDICTION = "progress_prediction"
    NUTRITION = "nutrition"
    TRAINER_ASSISTANT = "trainer_assistant"
    BUSINESS_INTELLIGENCE = "business_intelligence"


class AiConversationStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class AiMessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class AiMessageStatus(StrEnum):
    # user messages
    NO_REPLY = "no_reply"
    REPLY_PENDING = "reply_pending"
    REPLIED = "replied"
    REPLY_FAILED = "reply_failed"
    # assistant messages
    COMPLETED = "completed"


class AiUsageStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"  # refused before calling the provider (limits, consent, disabled)


class AiConsent(TimestampMixin, Base):
    """A user's AI consent in one gym (absent row = no consent to anything)."""

    __tablename__ = "ai_consents"

    gym_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gyms.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    ai_enabled: Mapped[bool] = mapped_column(default=False, server_default=false())
    personal_data_enabled: Mapped[bool] = mapped_column(default=False, server_default=false())
    history_enabled: Mapped[bool] = mapped_column(default=False, server_default=false())
    consented_at: Mapped[datetime | None]
    withdrawn_at: Mapped[datetime | None]


class AiGymSettings(Base):
    """Per-gym AI switch, model choice and monthly request limits (NULL = default/unlimited)."""

    __tablename__ = "ai_gym_settings"
    __table_args__ = (
        CheckConstraint(
            "monthly_user_limit IS NULL OR monthly_user_limit > 0", name="user_limit_positive"
        ),
        CheckConstraint(
            "monthly_gym_limit IS NULL OR monthly_gym_limit > 0", name="gym_limit_positive"
        ),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gyms.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(default=True, server_default=true())
    model: Mapped[str | None] = mapped_column(String(80))  # NULL = platform default
    monthly_user_limit: Mapped[int | None]
    monthly_gym_limit: Mapped[int | None]
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class AiConversation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "ai_conversations"
    __table_args__ = (
        Index("ix_ai_conversations_gym_id_user_id_updated_at", "gym_id", "user_id", "updated_at"),
        Index("ix_ai_conversations_expires_at", "expires_at"),
        CheckConstraint(f"feature IN ({_in(AiFeature)})", name="feature_valid"),
        CheckConstraint(f"status IN ({_in(AiConversationStatus)})", name="status_valid"),
        CheckConstraint("history_enabled OR expires_at IS NOT NULL", name="ephemeral_expires"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    feature: Mapped[str] = mapped_column(String(30))
    title: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active")
    # Snapshot of the history consent at creation: without it the conversation is temporary.
    history_enabled: Mapped[bool] = mapped_column(default=False, server_default=false())
    expires_at: Mapped[datetime | None]
    last_message_at: Mapped[datetime | None]


class AiMessage(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "ai_messages"
    __table_args__ = (
        Index("ix_ai_messages_conversation_id_created_at", "conversation_id", "created_at"),
        Index(
            "uq_ai_messages_reply_to_id",
            "reply_to_id",
            unique=True,
            postgresql_where=text("reply_to_id IS NOT NULL"),
        ),
        CheckConstraint(f"role IN ({_in(AiMessageRole)})", name="role_valid"),
        CheckConstraint(f"status IN ({_in(AiMessageStatus)})", name="status_valid"),
        CheckConstraint("char_length(content) <= 20000", name="content_length"),
        CheckConstraint("(role = 'assistant') = ai_generated", name="ai_generated_marks_assistant"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai_conversations.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(10))
    content: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(15))
    ai_generated: Mapped[bool] = mapped_column(default=False, server_default=false())
    reply_to_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_messages.id", ondelete="CASCADE")
    )
    provider: Mapped[str | None] = mapped_column(String(30))
    model: Mapped[str | None] = mapped_column(String(80))
    safety: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    # Fitness coach (Stage 3): knowledge sources the reply cites, and whether the reply used
    # the member's personal fitness data (only with consent).
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    personalized: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AiUsageEvent(UUIDPrimaryKeyMixin, Base):
    """Append-only usage record (no message content)."""

    __tablename__ = "ai_usage_events"
    __table_args__ = (
        Index("ix_ai_usage_events_gym_id_created_at", "gym_id", "created_at"),
        Index("ix_ai_usage_events_gym_id_user_id_created_at", "gym_id", "user_id", "created_at"),
        CheckConstraint(f"feature IN ({_in(AiFeature)})", name="feature_valid"),
        CheckConstraint(f"status IN ({_in(AiUsageStatus)})", name="status_valid"),
        CheckConstraint(
            "(input_tokens IS NULL OR input_tokens >= 0) AND "
            "(output_tokens IS NULL OR output_tokens >= 0)",
            name="tokens_not_negative",
        ),
        CheckConstraint("estimated_cost IS NULL OR estimated_cost >= 0", name="cost_not_negative"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_conversations.id", ondelete="SET NULL")
    )
    feature: Mapped[str] = mapped_column(String(30))
    provider: Mapped[str] = mapped_column(String(30))
    model: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(10))
    error_code: Mapped[str | None] = mapped_column(String(60))
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    cost_currency: Mapped[str | None] = mapped_column(String(3))
    latency_ms: Mapped[int | None]
    personal_data_used: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
