"""Knowledge base API (Milestone 6, Stage 2).

* Document management - owners/managers (`knowledge:manage`): upload, list, read, approve,
  reprocess, delete. Processing runs in the background (Celery).
* Search - anyone with `ai:use` and AI consent: semantic search with citations over the
  caller's gym only. The gym in the URL is a selector resolved against the caller's
  membership; request bodies reject unknown fields, so no gym id can be supplied there.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status
from pydantic import BaseModel, Field, StringConstraints

from app.api.deps import (
    DbSession,
    PaginationDep,
    RateLimiterDep,
    RequestMetaDep,
    SettingsDep,
    require_permission,
)
from app.core.rbac import Permission
from app.models import KnowledgeDocument
from app.models.knowledge import KnowledgeAudience, KnowledgeCategory, KnowledgeStatus
from app.schemas.common import Page, RequestSchema, error_responses
from app.services import knowledge as service
from app.services.tenancy import GymContext

KnowledgeManager = Annotated[GymContext, Depends(require_permission(Permission.KNOWLEDGE_MANAGE))]
AiUser = Annotated[GymContext, Depends(require_permission(Permission.AI_USE))]

router = APIRouter(prefix="/gyms/{gym_id}/knowledge", tags=["knowledge"])

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Query_ = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]


class DocumentOut(BaseModel):
    id: uuid.UUID
    title: str
    category: KnowledgeCategory
    audience: KnowledgeAudience
    filename: str
    format: str
    size_bytes: int
    status: KnowledgeStatus
    error_code: str | None
    attempts: int
    chunk_count: int
    page_count: int | None
    embedding_model: str | None
    approved: bool
    approved_at: datetime | None
    indexed_at: datetime | None
    searchable: bool = Field(description="Indexed and approved, so retrieval can return it.")
    created_at: datetime
    updated_at: datetime


def document_out(d: KnowledgeDocument) -> DocumentOut:
    return DocumentOut(
        id=d.id,
        title=d.title,
        category=KnowledgeCategory(d.category),
        audience=KnowledgeAudience(d.audience),
        filename=d.filename,
        format=d.format,
        size_bytes=d.size_bytes,
        status=KnowledgeStatus(d.status),
        error_code=d.error_code,
        attempts=d.attempts,
        chunk_count=d.chunk_count,
        page_count=d.page_count,
        embedding_model=d.embedding_model,
        approved=d.approved,
        approved_at=d.approved_at,
        indexed_at=d.indexed_at,
        searchable=d.approved and d.status == KnowledgeStatus.INDEXED,
        created_at=d.created_at,
        updated_at=d.updated_at,
    )


class ApprovalIn(RequestSchema):
    approved: bool


class SearchIn(RequestSchema):
    query: Query_
    categories: list[KnowledgeCategory] = Field(default_factory=list, max_length=5)
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    limit: int = Field(default=5, ge=1, le=20)


class PassageOut(BaseModel):
    citation: int
    source: str = Field(description='Human-readable reference, e.g. "[1] Squat Guide, p. 3".')
    document_id: uuid.UUID
    title: str
    category: KnowledgeCategory
    page: int | None
    section: str | None
    chunk_index: int
    score: float
    text: str


class SearchOut(BaseModel):
    results: list[PassageOut]
    disclaimer: str


@router.post(
    "/documents",
    status_code=status.HTTP_201_CREATED,
    response_model=DocumentOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Upload a fitness reference document (.txt, .md or .pdf); indexed in the background",
)
async def upload_document(
    file: Annotated[UploadFile, File()],
    title: Annotated[Title, Form()],
    category: Annotated[KnowledgeCategory, Form()],
    confirm_no_personal_data: Annotated[
        bool,
        Form(description="Confirms the file has no member records or personal health data."),
    ],
    ctx: KnowledgeManager,
    db: DbSession,
    settings: SettingsDep,
    meta: RequestMetaDep,
    request: Request,
    audience: Annotated[KnowledgeAudience, Form()] = KnowledgeAudience.MEMBERS,
) -> DocumentOut:
    data = await file.read(settings.knowledge_max_document_bytes + 1)  # bounded read
    document = await service.upload_document(
        db,
        ctx=ctx,
        settings=settings,
        filename=file.filename,
        data=data,
        title=title,
        category=category.value,
        audience=audience.value,
        confirm_no_personal_data=confirm_no_personal_data,
        meta=meta,
    )
    await request.app.state.knowledge_dispatcher("process", ctx.gym.id, document.id)
    await db.refresh(document)
    return document_out(document)


@router.get(
    "/documents",
    response_model=Page[DocumentOut],
    responses=error_responses(401, 403, 404, 422),
    summary="List knowledge documents",
)
async def list_documents(
    ctx: KnowledgeManager,
    db: DbSession,
    page: PaginationDep,
    status_filter: Annotated[KnowledgeStatus | None, Query(alias="status")] = None,
    category: KnowledgeCategory | None = None,
) -> Page[DocumentOut]:
    rows, total = await service.list_documents(
        db,
        gym_id=ctx.gym.id,
        limit=page.limit,
        offset=page.offset,
        status=status_filter.value if status_filter else None,
        category=category.value if category else None,
    )
    return Page(
        items=[document_out(d) for d in rows], total=total, limit=page.limit, offset=page.offset
    )


@router.get(
    "/documents/{document_id}",
    response_model=DocumentOut,
    responses=error_responses(401, 403, 404),
    summary="Get a knowledge document's metadata and processing status",
)
async def get_document(document_id: uuid.UUID, ctx: KnowledgeManager, db: DbSession) -> DocumentOut:
    return document_out(await service.get_document(db, gym_id=ctx.gym.id, document_id=document_id))


@router.put(
    "/documents/{document_id}/approval",
    response_model=DocumentOut,
    responses=error_responses(401, 403, 404, 422),
    summary="Approve (or withdraw approval of) a document for retrieval",
)
async def set_approval(
    document_id: uuid.UUID,
    payload: ApprovalIn,
    ctx: KnowledgeManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> DocumentOut:
    document = await service.set_approval(
        db, ctx=ctx, document_id=document_id, approved=payload.approved, meta=meta
    )
    return document_out(document)


@router.post(
    "/documents/{document_id}/reprocess",
    response_model=DocumentOut,
    status_code=status.HTTP_202_ACCEPTED,
    responses=error_responses(401, 403, 404, 409),
    summary="Re-run extraction and indexing (e.g. after a failure)",
)
async def reprocess_document(
    document_id: uuid.UUID,
    ctx: KnowledgeManager,
    db: DbSession,
    meta: RequestMetaDep,
    request: Request,
) -> DocumentOut:
    document = await service.request_reprocess(db, ctx=ctx, document_id=document_id, meta=meta)
    await request.app.state.knowledge_dispatcher("process", ctx.gym.id, document.id)
    await db.refresh(document)
    return document_out(document)


@router.delete(
    "/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401, 403, 404),
    summary="Delete a document, its chunks and its vectors",
)
async def delete_document(
    document_id: uuid.UUID,
    ctx: KnowledgeManager,
    db: DbSession,
    meta: RequestMetaDep,
    request: Request,
) -> Response:
    await service.delete_document(db, ctx=ctx, document_id=document_id, meta=meta)
    await request.app.state.knowledge_dispatcher("delete_vectors", ctx.gym.id, document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/search",
    response_model=SearchOut,
    responses=error_responses(401, 403, 404, 422, 429, 503),
    summary="Search the gym's approved knowledge documents (passages with citations)",
)
async def search(
    payload: SearchIn,
    ctx: AiUser,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    request: Request,
) -> SearchOut:
    await limiter.hit("knowledge-search", str(ctx.user.id), settings.rate_limit("knowledge_search"))
    passages = await service.search(
        db,
        ctx=ctx,
        settings=settings,
        embedder=request.app.state.embedder,
        store=request.app.state.vector_store,
        query=payload.query,
        categories=tuple(c.value for c in payload.categories),
        document_ids=tuple(payload.document_ids),
        limit=payload.limit,
    )
    return SearchOut(
        results=[
            PassageOut(
                citation=p.citation,
                source=p.source,
                document_id=p.document_id,
                title=p.title,
                category=KnowledgeCategory(p.category),
                page=p.page,
                section=p.section,
                chunk_index=p.chunk_index,
                score=p.score,
                text=p.text,
            )
            for p in passages
        ],
        disclaimer=service.KNOWLEDGE_DISCLAIMER,
    )
