"""Knowledge base and RAG retrieval (Milestone 6, Stage 2) against real PostgreSQL + RLS, with
the offline fake embedder and in-memory vector store (no paid APIs, no live services).

Covers: upload validation, background processing, citations, approval, authorization, tenant
isolation (API, RLS and planted foreign vectors), audience permissions, duplicate/ retry
safety, deletion consistency, external-service failures and audit without content."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from app.ai import documents
from app.ai.embeddings import EmbeddingError
from app.ai.vector_store import MemoryVectorStore, VectorPoint, VectorStoreError
from app.jobs import knowledge_delete_vectors, knowledge_process_document
from tests.integration.conftest import ApiFactory
from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    app_role_engine,
    bearer,
    create_owner,
    db_scalar,
    error_code,
)
from tests.integration.test_ai_foundation import consent, member_account
from tests.unit.test_knowledge_processing import make_pdf

SQUAT_MD = b"""# Squat technique

Keep the knees tracking over the toes and reach depth with a neutral spine. Brace the core
before each squat repetition and drive through the whole foot.

# Recovery

Sleep seven to nine hours and schedule deload weeks to recover from heavy training blocks.
"""
SECRET_PHRASE = b"Hamstring curls isolate the posterior thigh muscles for hypertrophy."


class Harness:
    def __init__(self, app: Any, client: AsyncClient) -> None:
        self.app, self.client = app, client
        self.jobs: list[tuple[str, uuid.UUID, uuid.UUID]] = []
        self.run_jobs = True

    @property
    def store(self) -> MemoryVectorStore:
        store = self.app.state.vector_store
        assert isinstance(store, MemoryVectorStore)
        return store

    async def dispatch(self, action: str, gym_id: uuid.UUID, document_id: uuid.UUID) -> None:
        self.jobs.append((action, gym_id, document_id))
        if self.run_jobs:
            await self.run(action, gym_id, document_id)

    async def run(self, action: str, gym_id: uuid.UUID, document_id: uuid.UUID) -> Any:
        if action == "process":
            return await knowledge_process_document(
                self.app.state.settings,
                gym_id=gym_id,
                document_id=document_id,
                engine=self.app.state.engine,
                embedder=self.app.state.embedder,
                store=self.app.state.vector_store,
            )
        return await knowledge_delete_vectors(
            self.app.state.settings,
            gym_id=gym_id,
            document_id=document_id,
            store=self.app.state.vector_store,
        )


@pytest.fixture
async def kb(make_api: ApiFactory) -> Harness:
    app, client = await make_api(
        ai_provider="fake",
        embedding_provider="fake",
        vector_store="memory",
        embedding_dimensions=256,
    )
    harness = Harness(app, client)
    app.state.knowledge_dispatcher = harness.dispatch
    return harness


def url(actor: Member, path: str, gym_id: str | None = None) -> str:
    return f"{API}/gyms/{gym_id or actor.gym_id}/knowledge{path}"


async def upload(
    kb: Harness,
    actor: Member,
    data: bytes = SQUAT_MD,
    *,
    filename: str = "squat.md",
    title: str = "Squat Guide",
    category: str = "exercise",
    audience: str = "members",
    confirm: bool = True,
) -> Any:
    return await kb.client.post(
        url(actor, "/documents"),
        files={"file": (filename, data, "application/octet-stream")},
        data={
            "title": title,
            "category": category,
            "audience": audience,
            "confirm_no_personal_data": str(confirm).lower(),
        },
        headers=bearer(actor.token),
    )


async def indexed(kb: Harness, actor: Member, approve: bool = True, **kw: Any) -> dict[str, Any]:
    resp = await upload(kb, actor, **kw)
    assert resp.status_code == 201, resp.text
    doc = dict(resp.json())
    assert doc["status"] == "indexed", doc
    if approve:
        resp = await kb.client.put(
            url(actor, f"/documents/{doc['id']}/approval"),
            json={"approved": True},
            headers=bearer(actor.token),
        )
        assert resp.status_code == 200 and resp.json()["searchable"], resp.text
        doc = dict(resp.json())
    return doc


async def search(kb: Harness, actor: Member, query: str, **body: Any) -> Any:
    return await kb.client.post(
        url(actor, "/search"), json={"query": query, **body}, headers=bearer(actor.token)
    )


async def results(kb: Harness, actor: Member, query: str, **body: Any) -> list[dict[str, Any]]:
    resp = await search(kb, actor, query, **body)
    assert resp.status_code == 200, resp.text
    return list(resp.json()["results"])


async def test_upload_process_approve_and_search_with_citations(kb: Harness) -> None:
    owner = await create_owner(kb.client, "kb-owner")
    await consent(kb.client, owner)
    doc = await indexed(kb, owner, approve=False)
    assert doc["chunk_count"] >= 2 and doc["embedding_model"] == "fake-hash-v1"
    assert "data" not in doc and "content_sha256" not in doc

    # Not approved yet: indexed but never retrievable.
    assert await results(kb, owner, "squat knees depth") == []
    await kb.client.put(
        url(owner, f"/documents/{doc['id']}/approval"),
        json={"approved": True},
        headers=bearer(owner.token),
    )
    pdf = await indexed(
        kb,
        owner,
        data=make_pdf(["Warm up for ten minutes.", "Bench press: retract the shoulder blades."]),
        filename="bench.pdf",
        title="Bench Basics",
        category="training",
    )
    assert pdf["page_count"] == 2

    resp = await search(kb, owner, "how deep should my squat be, knees over toes?")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "not medical advice" in body["disclaimer"]
    top = body["results"][0]
    assert top["citation"] == 1 and top["title"] == "Squat Guide"
    assert top["section"] == "Squat technique" and "knees tracking" in top["text"]
    assert top["source"] == "[1] Squat Guide - Squat technique"

    bench = await results(kb, owner, "bench press shoulder blades", categories=["training"])
    assert bench and all(r["title"] == "Bench Basics" for r in bench)
    assert bench[0]["page"] == 2 and bench[0]["source"].endswith(", p. 2")

    only = await results(kb, owner, "recover sleep", document_ids=[doc["id"]])
    assert only and {r["document_id"] for r in only} == {doc["id"]}

    # Members (with AI consent) can search but never manage.
    member = await member_account(kb.client, owner, "kim")
    assert (await search(kb, member, "squat depth")).status_code == 403  # no AI consent yet
    await consent(kb.client, member)
    assert (await results(kb, member, "squat depth knees"))[0]["title"] == "Squat Guide"

    # Audit: management actions recorded, without document text or file names.
    actions = await db_scalar(
        "SELECT string_agg(action || ':' || coalesce(details::text, ''), '|') FROM audit_logs "
        "WHERE action LIKE 'knowledge.%'"
    )
    assert "knowledge.document_uploaded" in actions
    assert "knowledge.document_approval_changed" in actions
    assert "knees" not in actions and "Bench press" not in actions and "squat.md" not in actions


async def test_only_owners_and_managers_manage_documents(kb: Harness) -> None:
    owner = await create_owner(kb.client, "kb-roles")
    manager = await add_staff(kb.client, owner, role="manager")
    assert (await upload(kb, manager)).status_code == 201
    doc_id = kb.jobs[-1][2]
    member = await member_account(kb.client, owner, "rolemember")
    trainer = await add_staff(kb.client, owner, role="trainer")
    receptionist = await add_staff(kb.client, owner, role="receptionist")
    for actor in (trainer, receptionist, member):
        h = bearer(actor.token)
        assert (await upload(kb, actor, data=b"other", filename="x.txt")).status_code == 403
        assert (await kb.client.get(url(actor, "/documents"), headers=h)).status_code == 403
        assert (
            await kb.client.delete(url(actor, f"/documents/{doc_id}"), headers=h)
        ).status_code == 403
        approve = await kb.client.put(
            url(actor, f"/documents/{doc_id}/approval"), json={"approved": True}, headers=h
        )
        assert approve.status_code == 403
    listing = await kb.client.get(url(owner, "/documents"), headers=bearer(owner.token))
    assert listing.json()["total"] == 1


async def test_upload_validation(kb: Harness) -> None:
    owner = await create_owner(kb.client, "kb-valid")
    cases = [
        ({"confirm": False}, "personal_data_confirmation_required"),
        ({"filename": "plan.docx", "data": b"PK\x03\x04"}, "unsupported_file_type"),
        ({"filename": "empty.txt", "data": b""}, "empty_document"),
        ({"filename": "fake.pdf", "data": b"hello"}, "invalid_document"),
        ({"filename": "big.txt", "data": b"a" * 1_000_001}, "document_too_large"),
        ({"category": "medical"}, None),
    ]
    for kwargs, code in cases:
        resp = await upload(kb, owner, **kwargs)  # type: ignore[arg-type]
        assert resp.status_code == 422, resp.text
        if code:
            assert error_code(resp) == code
    assert kb.jobs == []

    assert (await upload(kb, owner)).status_code == 201
    dup = await upload(kb, owner, title="Same file again")
    assert dup.status_code == 409 and error_code(dup) == "duplicate_document"


async def test_corrupted_and_personal_documents_fail_without_indexing(kb: Harness) -> None:
    owner = await create_owner(kb.client, "kb-fail")
    h = bearer(owner.token)
    bad = await upload(kb, owner, data=b"%PDF-1.7 broken \x00", filename="bad.pdf")
    assert bad.json()["status"] == "failed" and bad.json()["error_code"] == "corrupted_document"
    personal = await upload(
        kb, owner, data=b"Ram Thapa, member ID: 1042, phone 9812345678.", filename="r.txt"
    )
    body = personal.json()
    assert body["status"] == "failed" and body["error_code"] == "personal_data_detected"
    assert kb.store.points == {}
    assert await db_scalar("SELECT count(*) FROM knowledge_chunks") == 0
    # The failed document is visible to managers with its reason.
    got = await kb.client.get(url(owner, f"/documents/{body['id']}"), headers=h)
    assert got.json()["error_code"] == "personal_data_detected" and not got.json()["searchable"]


async def test_tenant_isolation(kb: Harness) -> None:
    owner_a = await create_owner(kb.client, "kb-gym-a")
    owner_b = await create_owner(kb.client, "kb-gym-b")
    for o in (owner_a, owner_b):
        await consent(kb.client, o)
    doc_a = await indexed(kb, owner_a, data=SECRET_PHRASE, filename="a.txt", title="A only")
    hb = bearer(owner_b.token)

    # Gym B cannot read, approve, reprocess or delete gym A's document through its own gym...
    approval: Any = {"approved": False}
    for method, path, body in (
        ("GET", f"/documents/{doc_a['id']}", None),
        ("PUT", f"/documents/{doc_a['id']}/approval", approval),
        ("POST", f"/documents/{doc_a['id']}/reprocess", None),
        ("DELETE", f"/documents/{doc_a['id']}", None),
    ):
        resp = await kb.client.request(method, url(owner_b, path), headers=hb, json=body)
        assert resp.status_code == 404, (method, path, resp.text)
    # ...nor by putting gym A's id in the URL (membership decides, not the client).
    resp = await kb.client.get(url(owner_b, "/documents", gym_id=owner_a.gym_id), headers=hb)
    assert resp.status_code in (403, 404)
    resp = await kb.client.post(
        url(owner_b, "/search", gym_id=owner_a.gym_id), json={"query": "hamstring"}, headers=hb
    )
    assert resp.status_code in (403, 404)
    # A gym id in the body is rejected outright.
    resp = await search(kb, owner_b, "hamstring curls", gym_id=owner_a.gym_id)
    assert resp.status_code == 422

    # Searching gym B (even naming gym A's document) never returns gym A's text.
    assert await results(kb, owner_b, "hamstring curls posterior thigh") == []
    assert await results(kb, owner_b, "hamstring curls", document_ids=[doc_a["id"]]) == []

    # Defense in depth: a planted vector carrying gym B's metadata but pointing at gym A's
    # chunk is dropped by the PostgreSQL re-check.
    vid = documents.vector_id(uuid.UUID(doc_a["id"]), 0)
    vector, _ = kb.store.points[vid]
    await kb.store.upsert(
        [
            VectorPoint(
                id=vid,
                vector=vector,
                gym_id=uuid.UUID(owner_b.gym_id),
                document_id=uuid.UUID(doc_a["id"]),
                chunk_index=0,
                category="exercise",
                audience="members",
                page=None,
            )
        ]
    )
    assert await results(kb, owner_b, "hamstring curls posterior thigh") == []

    # RLS: the runtime role in gym B's context sees none of gym A's rows.
    engine = app_role_engine()
    async with engine.connect() as conn, conn.begin():
        await conn.execute(
            text("SELECT set_config('app.current_gym_id', :g, true)"), {"g": owner_b.gym_id}
        )
        for table in ("knowledge_documents", "knowledge_chunks"):
            count = await conn.scalar(text(f"SELECT count(*) FROM {table}"))
            assert count == 0, table
    await engine.dispose()
    assert await db_scalar("SELECT count(*) FROM knowledge_chunks") >= 1  # rows do exist


async def test_staff_only_documents_are_hidden_from_members(kb: Harness) -> None:
    owner = await create_owner(kb.client, "kb-audience")
    await indexed(
        kb,
        owner,
        data=b"Trainer note: programme hamstring curls in the hypertrophy block.",
        filename="staff.txt",
        title="Coaching Notes",
        audience="staff",
    )
    trainer = await add_staff(kb.client, owner, role="trainer")
    member = await member_account(kb.client, owner, "audmember")
    for actor in (trainer, member):
        await consent(kb.client, actor)
    assert (await results(kb, trainer, "hamstring curls hypertrophy"))[0][
        "title"
    ] == "Coaching Notes"
    assert await results(kb, member, "hamstring curls hypertrophy") == []


async def test_retries_and_reprocessing_never_duplicate(kb: Harness) -> None:
    owner = await create_owner(kb.client, "kb-retry")
    doc = await indexed(kb, owner)
    gym_id, doc_id = uuid.UUID(owner.gym_id), uuid.UUID(doc["id"])
    points_before = dict(kb.store.points)
    assert len(points_before) == doc["chunk_count"]

    # A duplicated Celery delivery after success is a no-op.
    assert (await kb.run("process", gym_id, doc_id)).status == "skipped"
    # Explicit reprocess re-indexes in place: same vector ids, same chunk rows.
    resp = await kb.client.post(
        url(owner, f"/documents/{doc['id']}/reprocess"), headers=bearer(owner.token)
    )
    assert resp.status_code == 202 and resp.json()["status"] == "indexed"
    assert resp.json()["attempts"] == 2
    assert set(kb.store.points) == set(points_before)
    chunks = await db_scalar(
        "SELECT count(*) FROM knowledge_chunks WHERE document_id = :d", d=doc_id
    )
    assert chunks == doc["chunk_count"]
    assert resp.json()["approved"] is True  # approval survives re-indexing


class FlakyEmbedder:
    name, model, dimensions, configured = "flaky", "flaky-1", 256, True

    def __init__(self, real: Any) -> None:
        self.real, self.fail = real, True

    async def embed(self, texts: list[str], *, input_type: str) -> list[list[float]]:
        if self.fail:
            raise EmbeddingError("embeddings_http_503", "down", retryable=True)
        return list(await self.real.embed(texts, input_type=input_type))


async def test_embedding_outage_marks_failed_then_retry_succeeds(kb: Harness) -> None:
    owner = await create_owner(kb.client, "kb-outage")
    await consent(kb.client, owner)
    flaky = FlakyEmbedder(kb.app.state.embedder)
    kb.app.state.embedder = flaky
    kb.run_jobs = False
    resp = await upload(kb, owner)
    assert resp.json()["status"] == "pending"
    _, gym_id, doc_id = kb.jobs[-1]
    outcome = await kb.run("process", gym_id, doc_id)
    assert (outcome.status, outcome.error_code, outcome.retryable) == (
        "failed",
        "embeddings_http_503",
        True,  # the Celery task retries on this
    )
    got = await kb.client.get(url(owner, f"/documents/{doc_id}"), headers=bearer(owner.token))
    assert got.json()["status"] == "failed" and got.json()["error_code"] == "embeddings_http_503"
    assert kb.store.points == {}

    # Search while embeddings are down: clean 503, no stack trace or provider detail.
    down = await search(kb, owner, "squat depth")
    assert down.status_code == 503 and error_code(down) == "knowledge_unavailable"

    flaky.fail = False  # provider recovered: the Celery retry now succeeds
    assert (await kb.run("process", gym_id, doc_id)).status == "indexed"
    got = await kb.client.get(url(owner, f"/documents/{doc_id}"), headers=bearer(owner.token))
    assert got.json()["status"] == "indexed" and got.json()["error_code"] is None


class DownStore(MemoryVectorStore):
    async def upsert(self, points: list[VectorPoint]) -> None:
        raise VectorStoreError("vector_store_unreachable", "down", retryable=True)

    async def delete_document(self, *, gym_id: uuid.UUID, document_id: uuid.UUID) -> None:
        raise VectorStoreError("vector_store_unreachable", "down", retryable=True)

    async def search(self, vector: list[float], *, where: Any, limit: int) -> Any:
        raise VectorStoreError("vector_store_unreachable", "down", retryable=True)


async def test_vector_store_outage_is_handled(kb: Harness) -> None:
    owner = await create_owner(kb.client, "kb-qdrant-down")
    await consent(kb.client, owner)
    kb.app.state.vector_store = DownStore()
    resp = await upload(kb, owner)
    assert resp.status_code == 201
    assert resp.json()["status"] == "failed"
    assert resp.json()["error_code"] == "vector_store_unreachable"
    assert await db_scalar("SELECT count(*) FROM knowledge_chunks") == 0
    down = await search(kb, owner, "squat depth")
    assert down.status_code == 503 and error_code(down) == "knowledge_unavailable"


async def test_delete_removes_rows_and_vectors_consistently(kb: Harness) -> None:
    owner = await create_owner(kb.client, "kb-delete")
    await consent(kb.client, owner)
    keep = await indexed(kb, owner, data=SECRET_PHRASE, filename="keep.txt", title="Keep")
    gone = await indexed(kb, owner)
    h = bearer(owner.token)

    # Vector removal is queued after the database delete; simulate the queue being down so
    # the vectors linger - retrieval must still never return the deleted document.
    kb.run_jobs = False
    resp = await kb.client.delete(url(owner, f"/documents/{gone['id']}"), headers=h)
    assert resp.status_code == 204
    assert kb.jobs[-1][0] == "delete_vectors"
    assert any(p["document_id"] == gone["id"] for _, p in kb.store.points.values())
    assert all(r["document_id"] != gone["id"] for r in await results(kb, owner, "squat knees"))

    await kb.run(*kb.jobs[-1])  # the Celery task runs (or retries until Qdrant is back)
    assert {p["document_id"] for _, p in kb.store.points.values()} == {keep["id"]}
    assert (
        await db_scalar(
            "SELECT count(*) FROM knowledge_chunks WHERE document_id = :d", d=uuid.UUID(gone["id"])
        )
        == 0
    )
    assert (
        await kb.client.get(url(owner, f"/documents/{gone['id']}"), headers=h)
    ).status_code == 404
    assert (
        await db_scalar(
            "SELECT count(*) FROM audit_logs WHERE action = 'knowledge.document_deleted' "
            "AND target_id = :d",
            d=gone["id"],
        )
        == 1
    )

    # A job for a document deleted mid-processing cleans up after itself.
    assert (await kb.run("process", uuid.UUID(owner.gym_id), uuid.UUID(gone["id"]))).status == (
        "missing"
    )
