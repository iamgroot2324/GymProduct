"""Fitness knowledge base and RAG retrieval (Milestone 6, Stage 2).

Management (owners/managers, `knowledge:manage`): upload, list, approve, reprocess, delete.
Processing (Celery): extract -> screen for personal data -> chunk -> embed -> index.
Retrieval (`ai:use`): semantic search with citations, used by the future AI products.

Security model
* The gym always comes from the caller's authenticated membership (GymContext) or, in the
  worker, from the job arguments the API wrote; request bodies cannot carry a gym id.
* PostgreSQL is authoritative. RLS confines both tables to the current gym; on top of that
  every query here filters on the context gym explicitly.
* Retrieval applies the gym and audience as vector-store filters AND re-checks every hit
  in PostgreSQL (same gym, document indexed + approved, audience allowed for the caller's
  role, chunk still exists). Text is only ever returned from PostgreSQL rows.
* Uploaded documents are reference material, not medical guidance: they must be approved
  before they are retrievable and results carry a disclaimer.
* Audit entries and logs never contain document text or file contents.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.ai import documents
from app.ai.embeddings import EmbeddingError, EmbeddingProvider
from app.ai.vector_store import SearchFilter, VectorPoint, VectorStore, VectorStoreError
from app.core.config import Settings
from app.core.context import RequestMeta
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.core.rbac import GymRole
from app.db.base import utcnow
from app.models import AuditAction, KnowledgeChunk, KnowledgeDocument, KnowledgeStatus
from app.models.knowledge import KnowledgeAudience
from app.services.ai import AiNotAvailable, effective_settings, get_consent, require_consent
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext

logger = logging.getLogger(__name__)

EMBED_BATCH = 64
STALE_PROCESSING = timedelta(minutes=15)
KNOWLEDGE_DISCLAIMER = (
    "Passages come from reference documents provided by your gym. They are general fitness "
    "information, not medical advice; consult a qualified professional for health concerns."
)


class KnowledgeUnavailable(AiNotAvailable):
    code = "knowledge_unavailable"


# --- Management -----------------------------------------------------------------------------


def _rejected(exc: documents.DocumentRejected) -> UnprocessableError:
    return UnprocessableError(exc.message, code=exc.code)


async def upload_document(
    db: AsyncSession,
    *,
    ctx: GymContext,
    settings: Settings,
    filename: str | None,
    data: bytes,
    title: str,
    category: str,
    audience: str,
    confirm_no_personal_data: bool,
    meta: RequestMeta,
) -> KnowledgeDocument:
    if not confirm_no_personal_data:
        raise UnprocessableError(
            "Confirm the document contains no member records or personal health information.",
            code="personal_data_confirmation_required",
        )
    name = documents.clean_filename(filename)
    try:
        fmt = documents.detect_format(name, data, max_bytes=settings.knowledge_max_document_bytes)
    except documents.DocumentRejected as exc:
        raise _rejected(exc) from exc
    digest = hashlib.sha256(data).hexdigest()
    existing = await db.scalar(
        select(KnowledgeDocument.id).where(
            KnowledgeDocument.gym_id == ctx.gym.id, KnowledgeDocument.content_sha256 == digest
        )
    )
    if existing is not None:
        raise ConflictError(
            "This document is already in the knowledge base.", code="duplicate_document"
        )
    document = KnowledgeDocument(
        id=uuid.uuid4(),
        gym_id=ctx.gym.id,
        title=title,
        category=category,
        audience=audience,
        filename=name,
        format=fmt.value,
        size_bytes=len(data),
        content_sha256=digest,
        data=data,
        status=KnowledgeStatus.PENDING.value,
        uploaded_by_user_id=ctx.user.id,
    )
    db.add(document)
    record_audit_event(
        db,
        action=AuditAction.KNOWLEDGE_DOCUMENT_UPLOADED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="knowledge_document",
        target_id=document.id,
        details={
            "format": fmt.value,
            "size_bytes": len(data),
            "category": category,
            "audience": audience,
        },
    )
    try:
        await db.commit()
    except IntegrityError as exc:  # concurrent upload of the same file
        await db.rollback()
        raise ConflictError(
            "This document is already in the knowledge base.", code="duplicate_document"
        ) from exc
    return document


async def list_documents(
    db: AsyncSession,
    *,
    gym_id: uuid.UUID,
    limit: int,
    offset: int,
    status: str | None = None,
    category: str | None = None,
) -> tuple[list[KnowledgeDocument], int]:
    conditions = [KnowledgeDocument.gym_id == gym_id]
    if status is not None:
        conditions.append(KnowledgeDocument.status == status)
    if category is not None:
        conditions.append(KnowledgeDocument.category == category)
    total = await db.scalar(select(func.count()).select_from(KnowledgeDocument).where(*conditions))
    rows = await db.scalars(
        select(KnowledgeDocument)
        .where(*conditions)
        .order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id)
        .limit(limit)
        .offset(offset)
    )
    return list(rows), int(total or 0)


async def get_document(
    db: AsyncSession, *, gym_id: uuid.UUID, document_id: uuid.UUID
) -> KnowledgeDocument:
    document = await db.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == document_id, KnowledgeDocument.gym_id == gym_id
        )
    )
    if document is None:
        raise NotFoundError("Document not found.", code="knowledge_document_not_found")
    return document


async def set_approval(
    db: AsyncSession,
    *,
    ctx: GymContext,
    document_id: uuid.UUID,
    approved: bool,
    meta: RequestMeta,
) -> KnowledgeDocument:
    document = await get_document(db, gym_id=ctx.gym.id, document_id=document_id)
    if document.approved != approved:
        document.approved = approved
        document.approved_at = utcnow() if approved else None
        document.approved_by_user_id = ctx.user.id if approved else None
        record_audit_event(
            db,
            action=AuditAction.KNOWLEDGE_DOCUMENT_APPROVAL_CHANGED,
            meta=meta,
            actor_user_id=ctx.user.id,
            gym_id=ctx.gym.id,
            target_type="knowledge_document",
            target_id=document.id,
            details={"approved": approved},
        )
        await db.commit()
        await db.refresh(document)
    return document


async def request_reprocess(
    db: AsyncSession, *, ctx: GymContext, document_id: uuid.UUID, meta: RequestMeta
) -> KnowledgeDocument:
    document = await get_document(db, gym_id=ctx.gym.id, document_id=document_id)
    if (
        document.status == KnowledgeStatus.PROCESSING
        and document.updated_at > utcnow() - STALE_PROCESSING
    ):
        raise ConflictError("The document is being processed.", code="knowledge_document_busy")
    document.status = KnowledgeStatus.PENDING.value
    document.error_code = None
    record_audit_event(
        db,
        action=AuditAction.KNOWLEDGE_DOCUMENT_REPROCESSED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="knowledge_document",
        target_id=document.id,
    )
    await db.commit()
    await db.refresh(document)
    return document


async def delete_document(
    db: AsyncSession, *, ctx: GymContext, document_id: uuid.UUID, meta: RequestMeta
) -> None:
    """Delete the document and its chunks (cascade) in PostgreSQL. The caller then removes
    its vectors; until that succeeds, retrieval ignores them (no matching chunk rows)."""
    document = await get_document(db, gym_id=ctx.gym.id, document_id=document_id)
    await db.execute(
        delete(KnowledgeDocument).where(
            KnowledgeDocument.id == document.id, KnowledgeDocument.gym_id == ctx.gym.id
        )
    )
    record_audit_event(
        db,
        action=AuditAction.KNOWLEDGE_DOCUMENT_DELETED,
        meta=meta,
        actor_user_id=ctx.user.id,
        gym_id=ctx.gym.id,
        target_type="knowledge_document",
        target_id=document.id,
        details={"chunks": document.chunk_count},
    )
    await db.commit()


# --- Processing (background) ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ProcessOutcome:
    status: str  # indexed | failed | skipped | missing
    error_code: str | None = None
    retryable: bool = False


async def _mark_failed(
    db: AsyncSession, gym_id: uuid.UUID, document_id: uuid.UUID, code: str
) -> None:
    await db.execute(
        update(KnowledgeDocument)
        .where(KnowledgeDocument.id == document_id, KnowledgeDocument.gym_id == gym_id)
        .values(status=KnowledgeStatus.FAILED.value, error_code=code[:60], updated_at=utcnow())
    )
    await db.commit()


async def process_document(
    db: AsyncSession,
    *,
    settings: Settings,
    embedder: EmbeddingProvider,
    store: VectorStore,
    gym_id: uuid.UUID,
    document_id: uuid.UUID,
) -> ProcessOutcome:
    """Index one document. Idempotent and safe to retry or run twice: vector ids are
    deterministic, stale vectors of the document are removed first, and chunk rows are
    replaced in one transaction."""
    document = await db.scalar(
        select(KnowledgeDocument)
        .options(undefer(KnowledgeDocument.data))
        .where(KnowledgeDocument.id == document_id, KnowledgeDocument.gym_id == gym_id)
        .with_for_update()
    )
    if document is None:
        await db.rollback()
        return ProcessOutcome("missing")
    if document.status == KnowledgeStatus.INDEXED:
        await db.rollback()
        return ProcessOutcome("skipped")  # duplicate dispatch; reprocess resets status first
    document.status = KnowledgeStatus.PROCESSING.value
    document.error_code = None
    document.attempts += 1
    fmt, data = document.format, document.data
    category, audience = document.category, document.audience
    await db.commit()

    try:
        pages = documents.extract_pages(fmt, data)
        if documents.personal_data_findings(pages):
            # Never index member records / personal data; the kinds found are not stored
            # with any matched text.
            raise documents.DocumentRejected(
                "personal_data_detected",
                "The document appears to contain personal data and was not indexed.",
            )
        chunks = documents.chunk_pages(
            pages,
            fmt,
            chunk_chars=settings.knowledge_chunk_chars,
            overlap=settings.knowledge_chunk_overlap,
        )
        vectors: list[list[float]] = []
        for start in range(0, len(chunks), EMBED_BATCH):
            batch = [chunk.text for chunk in chunks[start : start + EMBED_BATCH]]
            vectors.extend(await embedder.embed(batch, input_type="document"))
        if len(vectors) != len(chunks):
            raise EmbeddingError("embeddings_bad_response", "Embedding count mismatch.")
        points = [
            VectorPoint(
                id=documents.vector_id(document_id, chunk.index),
                vector=vector,
                gym_id=gym_id,
                document_id=document_id,
                chunk_index=chunk.index,
                category=category,
                audience=audience,
                page=chunk.page,
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]
        await store.delete_document(gym_id=gym_id, document_id=document_id)
        await store.upsert(points)
    except documents.DocumentRejected as exc:
        await _mark_failed(db, gym_id, document_id, exc.code)
        return ProcessOutcome("failed", exc.code)
    except (EmbeddingError, VectorStoreError) as exc:
        logger.warning("Knowledge indexing failed for document %s: %s", document_id, exc.code)
        await _mark_failed(db, gym_id, document_id, exc.code)
        return ProcessOutcome("failed", exc.code, exc.retryable)

    locked = await db.scalar(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.id == document_id, KnowledgeDocument.gym_id == gym_id)
        .with_for_update()
    )
    if locked is None:  # deleted while we were embedding: drop the vectors just written
        await db.rollback()
        await store.delete_document(gym_id=gym_id, document_id=document_id)
        return ProcessOutcome("missing")
    await db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.document_id == document_id))
    db.add_all(
        KnowledgeChunk(
            document_id=document_id,
            chunk_index=chunk.index,
            gym_id=gym_id,
            vector_id=documents.vector_id(document_id, chunk.index),
            page=chunk.page,
            section=chunk.section,
            content=chunk.text,
        )
        for chunk in chunks
    )
    locked.status = KnowledgeStatus.INDEXED.value
    locked.error_code = None
    locked.chunk_count = len(chunks)
    locked.page_count = max((p.number or 0 for p in pages), default=0) or None
    locked.embedding_model = embedder.model
    locked.indexed_at = utcnow()
    await db.commit()
    return ProcessOutcome("indexed")


# --- Retrieval ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Passage:
    citation: int
    document_id: uuid.UUID
    title: str
    category: str
    page: int | None
    section: str | None
    chunk_index: int
    score: float
    text: str

    @property
    def source(self) -> str:
        where = f", p. {self.page}" if self.page else ""
        section = f" - {self.section}" if self.section else ""
        return f"[{self.citation}] {self.title}{section}{where}"


def allowed_audiences(role: GymRole | str) -> tuple[str, ...]:
    """Members retrieve member-audience documents only; staff retrieve both."""
    if GymRole(role) == GymRole.MEMBER:
        return (KnowledgeAudience.MEMBERS.value,)
    return (KnowledgeAudience.MEMBERS.value, KnowledgeAudience.STAFF.value)


async def search(
    db: AsyncSession,
    *,
    ctx: GymContext,
    settings: Settings,
    embedder: EmbeddingProvider,
    store: VectorStore,
    query: str,
    categories: tuple[str, ...] = (),
    document_ids: tuple[uuid.UUID, ...] = (),
    limit: int = 5,
) -> list[Passage]:
    """Semantic search over the caller's gym knowledge base (also the retrieval step for the
    future AI products). The gym comes only from `ctx`."""
    require_consent(await get_consent(db, ctx))
    if not (await effective_settings(db, ctx.gym.id, settings)).enabled:
        raise AiNotAvailable("AI features are turned off for this gym.")
    return await retrieve(
        db,
        gym_id=ctx.gym.id,
        audiences=allowed_audiences(ctx.role),
        embedder=embedder,
        store=store,
        query=query,
        categories=categories,
        document_ids=document_ids,
        limit=limit,
    )


async def retrieve(
    db: AsyncSession,
    *,
    gym_id: uuid.UUID,
    audiences: tuple[str, ...],
    embedder: EmbeddingProvider,
    store: VectorStore,
    query: str,
    categories: tuple[str, ...] = (),
    document_ids: tuple[uuid.UUID, ...] = (),
    limit: int = 5,
) -> list[Passage]:
    """Retrieval core shared by search and the AI products. `gym_id` and `audiences` must come
    from the authenticated membership (API) or from the membership row (worker), never from
    client input. Raises KnowledgeUnavailable when embeddings/vector store are down."""
    try:
        [vector] = await embedder.embed([query], input_type="query")
        hits = await store.search(
            vector,
            where=SearchFilter(
                gym_id=gym_id,
                audiences=audiences,
                categories=categories,
                document_ids=document_ids,
            ),
            limit=min(limit * 4, 100),
        )
    except (EmbeddingError, VectorStoreError) as exc:
        logger.warning("Knowledge search unavailable: %s", exc.code)
        raise KnowledgeUnavailable("Knowledge search is unavailable right now.") from exc

    hits = [hit for hit in hits if hit.gym_id == gym_id and hit.score > 0]
    if not hits:
        return []
    conditions = [
        KnowledgeChunk.vector_id.in_([hit.id for hit in hits]),
        KnowledgeChunk.gym_id == gym_id,
        KnowledgeDocument.gym_id == gym_id,
        KnowledgeDocument.status == KnowledgeStatus.INDEXED.value,
        KnowledgeDocument.approved.is_(True),
        KnowledgeDocument.audience.in_(audiences),
    ]
    if categories:
        conditions.append(KnowledgeDocument.category.in_(categories))
    if document_ids:
        conditions.append(KnowledgeDocument.id.in_(document_ids))
    rows = (
        await db.execute(
            select(KnowledgeChunk, KnowledgeDocument)
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
            .where(*conditions)
        )
    ).all()
    by_vector = {chunk.vector_id: (chunk, doc) for chunk, doc in rows}
    passages: list[Passage] = []
    for hit in hits:
        found = by_vector.get(hit.id)
        if found is None or found[0].document_id != hit.document_id:
            continue  # stale, deleted, unapproved, foreign or not permitted: never returned
        chunk, doc = found
        passages.append(
            Passage(
                citation=len(passages) + 1,
                document_id=doc.id,
                title=doc.title,
                category=doc.category,
                page=chunk.page,
                section=chunk.section,
                chunk_index=chunk.chunk_index,
                score=round(hit.score, 4),
                text=chunk.content,
            )
        )
        if len(passages) >= limit:
            break
    return passages
