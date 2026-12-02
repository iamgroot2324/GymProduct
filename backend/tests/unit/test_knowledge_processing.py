"""Knowledge base building blocks (Milestone 6, Stage 2): validation, extraction, chunking,
personal-data screening, embeddings and vector stores - offline (mocked HTTP only)."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
from fpdf import FPDF

from app.ai import documents
from app.ai.documents import DocumentRejected, Page
from app.ai.embeddings import (
    DisabledEmbeddings,
    EmbeddingError,
    EmbeddingUnavailable,
    FakeEmbeddings,
    VoyageEmbeddings,
    build_embedder,
)
from app.ai.vector_store import (
    DisabledVectorStore,
    MemoryVectorStore,
    QdrantVectorStore,
    SearchFilter,
    VectorPoint,
    VectorStoreError,
    VectorStoreUnavailable,
    build_vector_store,
)
from app.models.knowledge import KnowledgeFormat
from tests.settings import make_settings

MAX = 100_000
E0 = [1.0] + [0.0] * 7
E1 = [0.0, 1.0] + [0.0] * 6


def make_pdf(pages: list[str]) -> bytes:
    pdf = FPDF()
    pdf.set_font("helvetica", size=12)
    for text in pages:
        pdf.add_page()
        pdf.multi_cell(0, 8, text)
    return bytes(pdf.output())


# --- Validation & extraction ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("notes.docx", b"hello", "unsupported_file_type"),
        ("run.exe", b"MZ...", "unsupported_file_type"),
        ("noext", b"hello", "unsupported_file_type"),
        ("empty.txt", b"", "empty_document"),
        ("blank.md", b"   \n\n  ", "empty_document"),
        ("big.txt", b"a" * (MAX + 1), "document_too_large"),
        ("fake.pdf", b"not a pdf at all", "invalid_document"),
        ("latin1.txt", "caf\xe9".encode("latin-1"), "invalid_document"),
        ("binary.txt", b"abc\x00def", "invalid_document"),
    ],
)
def test_invalid_documents_are_rejected(name: str, data: bytes, code: str) -> None:
    with pytest.raises(DocumentRejected) as info:
        documents.detect_format(name, data, max_bytes=MAX)
    assert info.value.code == code


def test_format_detection_and_filename_cleaning() -> None:
    assert documents.detect_format("a.TXT", b"Squats", max_bytes=MAX) is KnowledgeFormat.TEXT
    assert documents.detect_format("a.md", b"# Hi", max_bytes=MAX) is KnowledgeFormat.MARKDOWN
    assert documents.detect_format("a.pdf", b"%PDF-1.7 x", max_bytes=MAX) is KnowledgeFormat.PDF
    assert documents.clean_filename("C:\\fakepath\\..\\guide.pdf") == "guide.pdf"
    assert documents.clean_filename("../../etc/passwd") == "passwd"
    assert documents.clean_filename(None) == "document"


def test_text_extraction_normalizes_whitespace_and_bom() -> None:
    data = "\ufeffDeadlift  basics\r\n\r\n\r\n\r\nKeep a\tneutral spine.\x07".encode()
    [page] = documents.extract_pages("text", data)
    assert page.number is None
    assert page.text == "Deadlift basics\n\nKeep a neutral spine."


def test_pdf_extraction_keeps_page_numbers() -> None:
    data = make_pdf(["Squat depth guidance.", "Bench press setup and bracing."])
    pages = documents.extract_pages("pdf", data)
    assert [p.number for p in pages] == [1, 2]
    assert "Squat depth" in pages[0].text and "Bench press" in pages[1].text


def test_corrupted_and_image_only_pdfs_fail_safely() -> None:
    with pytest.raises(DocumentRejected) as info:
        documents.extract_pages("pdf", b"%PDF-1.7\n garbage \x00\x01 no xref")
    assert info.value.code == "corrupted_document"
    blank = FPDF()
    blank.add_page()
    with pytest.raises(DocumentRejected) as info:
        documents.extract_pages("pdf", bytes(blank.output()))
    assert info.value.code == "no_extractable_text"


# --- Personal data screening ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Contact jane.doe@example.com for results", "email"),
        ("Call +977 9812345678 to book", "phone_number"),
        ("Name: Ram. Date of birth 1990-01-01", "personal_record_field"),
        ("Member ID: 4411 attended 3 sessions", "personal_record_field"),
        ("Diagnosis: hypertension", "personal_record_field"),
    ],
)
def test_personal_data_is_detected(text: str, kind: str) -> None:
    assert kind in documents.personal_data_findings([Page(None, text)])


def test_general_fitness_text_is_not_flagged() -> None:
    text = (
        "Do 3 x 10 reps at 60-70% of 1RM. Rest 90 seconds. Aim for 1.6-2.2 g/kg protein "
        "and 2000 - 2500 kcal on training days. Week 1-4: base phase. Tempo 3-1-1-0."
    )
    assert documents.personal_data_findings([Page(None, text)]) == []


# --- Chunking -------------------------------------------------------------------------------


def test_chunks_respect_size_overlap_pages_and_sections() -> None:
    para = " ".join(f"Sentence {i} about progressive overload." for i in range(40))
    md = f"# Strength\n\nIntro line.\n\n{para}\n\n## Recovery\n\nSleep eight hours."
    chunks = documents.chunk_pages([Page(None, md)], "markdown", chunk_chars=300, overlap=60)
    assert all(len(c.text) <= 300 for c in chunks)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert chunks[0].section == "Strength"
    assert chunks[-1].section == "Recovery" and chunks[-1].text.startswith("## Recovery")
    # overlap: consecutive chunks inside one section share some words
    first_words = set(chunks[1].text.split()[:6])
    assert first_words & set(chunks[0].text.split())

    pdf_chunks = documents.chunk_pages(
        [Page(1, "Page one text."), Page(2, "Page two text.")],
        "pdf",
        chunk_chars=500,
        overlap=50,
    )
    assert [(c.page, c.text) for c in pdf_chunks] == [(1, "Page one text."), (2, "Page two text.")]


def test_very_long_word_runs_are_hard_split() -> None:
    chunks = documents.chunk_pages([Page(None, "x" * 2500)], "text", chunk_chars=1000, overlap=0)
    assert [len(c.text) for c in chunks] == [1000, 1000, 500]


def test_vector_ids_are_deterministic() -> None:
    doc = uuid.uuid4()
    assert documents.vector_id(doc, 3) == documents.vector_id(doc, 3)
    assert documents.vector_id(doc, 3) != documents.vector_id(doc, 4)
    assert documents.vector_id(doc, 3) != documents.vector_id(uuid.uuid4(), 3)


# --- Embeddings -----------------------------------------------------------------------------


async def test_fake_embeddings_are_deterministic_and_semantic() -> None:
    fake = FakeEmbeddings(64)
    a, b, c = await fake.embed(
        ["squat depth and knee position", "knee position in the squat", "protein intake"],
        input_type="document",
    )
    assert (
        len(a) == 64
        and a == (await fake.embed(["squat depth and knee position"], input_type="query"))[0]
    )

    def dot(x: list[float], y: list[float]) -> float:
        return sum(i * j for i, j in zip(x, y, strict=True))

    assert dot(a, b) > dot(a, c)


async def test_disabled_and_unconfigured_embeddings_raise() -> None:
    with pytest.raises(EmbeddingUnavailable):
        await DisabledEmbeddings(8).embed(["x"], input_type="query")
    voyage = build_embedder(make_settings(embedding_provider="voyage"))
    assert isinstance(voyage, VoyageEmbeddings) and not voyage.configured
    with pytest.raises(EmbeddingUnavailable):
        await voyage.embed(["x"], input_type="query")


def voyage(handler: Any, dims: int = 8) -> VoyageEmbeddings:
    settings = make_settings(
        embedding_provider="voyage", voyage_api_key="vk-test-secret", embedding_dimensions=dims
    )
    return VoyageEmbeddings(settings, transport=httpx.MockTransport(handler))


async def test_voyage_request_and_response_mapping() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["Authorization"]
        seen["body"] = json.loads(request.content)
        data = [{"index": 1, "embedding": E1}, {"index": 0, "embedding": E0}]
        return httpx.Response(200, json={"data": data})

    vectors = await voyage(handler).embed(["a", "b"], input_type="document")
    assert vectors == [E0, E1]  # ordered by index
    assert seen["auth"] == "Bearer vk-test-secret"
    assert seen["body"]["input_type"] == "document" and seen["body"]["output_dimension"] == 8


@pytest.mark.parametrize(
    ("response", "code", "retryable"),
    [
        (httpx.Response(429), "embeddings_http_429", True),
        (httpx.Response(503), "embeddings_http_503", True),
        (httpx.Response(401), "embeddings_http_401", False),
        (
            httpx.Response(200, json={"data": [{"index": 0, "embedding": [1]}]}),
            "embeddings_bad_response",
            False,
        ),
        (httpx.Response(200, text="not json"), "embeddings_bad_response", False),
    ],
)
async def test_voyage_failures_map_to_safe_errors(
    response: httpx.Response, code: str, retryable: bool
) -> None:
    with pytest.raises(EmbeddingError) as info:
        await voyage(lambda _: response).embed(["a"], input_type="query")
    assert (info.value.code, info.value.retryable) == (code, retryable)
    assert "vk-test-secret" not in str(info.value)


async def test_voyage_network_failure_is_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(EmbeddingError) as info:
        await voyage(handler).embed(["a"], input_type="query")
    assert info.value.code == "embeddings_unreachable" and info.value.retryable


# --- Vector stores --------------------------------------------------------------------------


def point(
    gym: uuid.UUID, doc: uuid.UUID, index: int, vector: list[float], **kw: Any
) -> VectorPoint:
    return VectorPoint(
        id=documents.vector_id(doc, index),
        vector=vector,
        gym_id=gym,
        document_id=doc,
        chunk_index=index,
        category=kw.get("category", "exercise"),
        audience=kw.get("audience", "members"),
        page=None,
    )


async def test_memory_store_enforces_gym_audience_and_filters() -> None:
    store = MemoryVectorStore()
    gym_a, gym_b, doc_a, doc_b, doc_s = (uuid.uuid4() for _ in range(5))
    await store.upsert(
        [
            point(gym_a, doc_a, 0, [1, 0]),
            point(gym_b, doc_b, 0, [1, 0]),
            point(gym_a, doc_s, 0, [1, 0], audience="staff", category="nutrition"),
        ]
    )
    await store.upsert([point(gym_a, doc_a, 0, [1, 0])])  # same id: overwritten, not added
    assert len(store.points) == 3

    members = SearchFilter(gym_id=gym_a, audiences=("members",))
    hits = await store.search([1, 0], where=members, limit=10)
    assert [(h.gym_id, h.document_id) for h in hits] == [(gym_a, doc_a)]
    staff = SearchFilter(gym_id=gym_a, audiences=("members", "staff"), categories=("nutrition",))
    assert [h.document_id for h in await store.search([1, 0], where=staff, limit=10)] == [doc_s]

    await store.delete_document(gym_id=gym_b, document_id=doc_a)  # wrong gym: no effect
    assert len(store.points) == 3
    await store.delete_document(gym_id=gym_a, document_id=doc_a)
    assert len(store.points) == 2


async def test_disabled_store_raises() -> None:
    store = build_vector_store(make_settings())
    assert isinstance(store, DisabledVectorStore)
    with pytest.raises(VectorStoreUnavailable):
        await store.search([1.0], where=SearchFilter(uuid.uuid4(), ("members",)), limit=1)


class FakeQdrant:
    """Records requests; answers like Qdrant's REST API."""

    def __init__(self, *, exists: bool = True, size: int = 8, fail: int | None = None) -> None:
        self.requests: list[tuple[str, str, Any]] = []
        self.exists, self.size, self.fail = exists, size, fail

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body: Any = json.loads(request.content) if request.content else {}
        self.requests.append((request.method, request.url.path, body))
        if self.fail is not None:
            return httpx.Response(self.fail)
        if request.method == "GET":
            if not self.exists:
                return httpx.Response(404)
            config = {"params": {"vectors": {"size": self.size}}}
            return httpx.Response(200, json={"result": {"config": config}})
        if request.url.path.endswith("/points/search"):
            gym = body["filter"]["must"][0]["match"]["value"]
            payload = {"gym_id": gym, "document_id": str(uuid.UUID(int=1)), "chunk_index": 0}
            hit = {"id": str(uuid.UUID(int=2)), "score": 0.9, "payload": payload}
            return httpx.Response(200, json={"result": [hit]})
        return httpx.Response(200, json={"result": {"status": "acknowledged"}})


def qdrant(fake: FakeQdrant, **overrides: Any) -> QdrantVectorStore:
    settings = make_settings(
        vector_store="qdrant",
        qdrant_url="http://qdrant.test:6333",
        qdrant_api_key="qd-secret",
        embedding_dimensions=8,
        **overrides,
    )
    return QdrantVectorStore(settings, transport=httpx.MockTransport(fake))


async def test_qdrant_creates_collection_and_always_filters_by_gym() -> None:
    fake = FakeQdrant(exists=False)
    store = qdrant(fake)
    gym, doc = uuid.uuid4(), uuid.uuid4()
    await store.upsert([point(gym, doc, 0, E0)])
    hits = await store.search(
        E0,
        where=SearchFilter(gym, ("members",), ("exercise",), (doc,)),
        limit=3,
    )
    await store.delete_document(gym_id=gym, document_id=doc)

    paths = [(m, p) for m, p, _ in fake.requests]
    assert ("PUT", "/collections/gymnexus_knowledge") in paths
    assert sum(1 for _, p in paths if p.endswith("/index")) == 4
    upsert = next(b for m, p, b in fake.requests if p.endswith("/points"))
    assert upsert["points"][0]["id"] == str(documents.vector_id(doc, 0))
    assert "text" not in upsert["points"][0]["payload"]  # no document text in Qdrant
    search = next(b for _, p, b in fake.requests if p.endswith("/points/search"))
    assert search["filter"]["must"][0] == {"key": "gym_id", "match": {"value": str(gym)}}
    assert {"key": "document_id", "match": {"any": [str(doc)]}} in search["filter"]["must"]
    assert hits[0].gym_id == gym
    delete = next(b for _, p, b in fake.requests if p.endswith("/points/delete"))
    assert {"key": "gym_id", "match": {"value": str(gym)}} in delete["filter"]["must"]


async def test_qdrant_failures_are_safe() -> None:
    with pytest.raises(VectorStoreError) as info:
        await qdrant(FakeQdrant(fail=503)).search(
            E0, where=SearchFilter(uuid.uuid4(), ("members",)), limit=1
        )
    assert info.value.code == "vector_store_http_503" and info.value.retryable
    assert "qd-secret" not in str(info.value)

    with pytest.raises(VectorStoreError) as info:
        await qdrant(FakeQdrant(size=1536)).upsert([point(uuid.uuid4(), uuid.uuid4(), 0, [1, 0])])
    assert info.value.code == "vector_dimension_mismatch" and not info.value.retryable

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    store = QdrantVectorStore(
        make_settings(vector_store="qdrant", qdrant_url="http://qdrant.test:6333"),
        transport=httpx.MockTransport(down),
    )
    with pytest.raises(VectorStoreError) as info:
        await store.delete_document(gym_id=uuid.uuid4(), document_id=uuid.uuid4())
    assert info.value.code == "vector_store_unreachable" and info.value.retryable

    unconfigured = build_vector_store(make_settings(vector_store="qdrant"))
    with pytest.raises(VectorStoreUnavailable):
        await unconfigured.upsert([point(uuid.uuid4(), uuid.uuid4(), 0, [1, 0])])
