"""Fitness knowledge base (Milestone 6, Stage 2): gym documents and their text chunks.

* A document is reference material a gym owner/manager uploaded (exercise technique, workout
  programming, training principles, general nutrition). It is never treated as medical
  guidance and is only retrievable once processed (`indexed`) AND explicitly `approved`.
* `audience` limits who may retrieve it: `members` (everyone in the gym with AI access) or
  `staff` (staff roles only). It is fixed at upload because it is copied to the vectors.
* PostgreSQL is the source of truth. Chunk text lives here (RLS: current gym only); the
  vector store holds only vectors plus ids/metadata, and every search result is re-checked
  against these rows, so a stale or foreign vector can never surface text.
* `content_sha256` is unique per gym: the same file cannot be indexed twice.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow


def _in(enum: type[StrEnum]) -> str:
    return ", ".join(f"'{item.value}'" for item in enum)


class KnowledgeCategory(StrEnum):
    EXERCISE = "exercise"
    WORKOUT = "workout"
    TRAINING = "training"
    NUTRITION = "nutrition"
    GENERAL_FITNESS = "general_fitness"


class KnowledgeAudience(StrEnum):
    MEMBERS = "members"  # anyone in the gym with AI access (members and staff)
    STAFF = "staff"  # staff roles only


class KnowledgeFormat(StrEnum):
    TEXT = "text"
    MARKDOWN = "markdown"
    PDF = "pdf"


class KnowledgeStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    INDEXED = "indexed"
    FAILED = "failed"


class KnowledgeDocument(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        UniqueConstraint("gym_id", "content_sha256", name="uq_knowledge_documents_gym_sha256"),
        Index("ix_knowledge_documents_gym_id_created_at", "gym_id", "created_at"),
        CheckConstraint(f"category IN ({_in(KnowledgeCategory)})", name="category_valid"),
        CheckConstraint(f"audience IN ({_in(KnowledgeAudience)})", name="audience_valid"),
        CheckConstraint(f"format IN ({_in(KnowledgeFormat)})", name="format_valid"),
        CheckConstraint(f"status IN ({_in(KnowledgeStatus)})", name="status_valid"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint("chunk_count >= 0 AND attempts >= 0", name="counts_not_negative"),
    )

    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(20))
    audience: Mapped[str] = mapped_column(String(10))
    filename: Mapped[str] = mapped_column(String(200))
    format: Mapped[str] = mapped_column(String(10))
    size_bytes: Mapped[int]
    content_sha256: Mapped[str] = mapped_column(String(64))
    # The uploaded file, kept for (re)processing; never returned by the API.
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    status: Mapped[str] = mapped_column(String(12), default="pending", server_default="pending")
    error_code: Mapped[str | None] = mapped_column(String(60))
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    chunk_count: Mapped[int] = mapped_column(default=0, server_default="0")
    page_count: Mapped[int | None]
    embedding_model: Mapped[str | None] = mapped_column(String(80))
    indexed_at: Mapped[datetime | None]
    approved: Mapped[bool] = mapped_column(default=False, server_default=false())
    approved_at: Mapped[datetime | None]
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        CheckConstraint("chunk_index >= 0", name="index_not_negative"),
        CheckConstraint("page IS NULL OR page >= 1", name="page_positive"),
        CheckConstraint("char_length(content) BETWEEN 1 AND 10000", name="content_length"),
        Index("ix_knowledge_chunks_gym_id", "gym_id"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"), primary_key=True
    )
    chunk_index: Mapped[int] = mapped_column(primary_key=True)
    gym_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gyms.id", ondelete="CASCADE"))
    # Deterministic id of this chunk's vector (uuid5 of document id + index): retries
    # overwrite the same point instead of adding duplicates.
    vector_id: Mapped[uuid.UUID] = mapped_column(unique=True)
    page: Mapped[int | None]
    section: Mapped[str | None] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
