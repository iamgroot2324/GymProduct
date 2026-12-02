"""Vector store abstraction for the knowledge base (Milestone 6, Stage 2).

Selected from settings only (VECTOR_STORE):

* "disabled" (default) - every call raises VectorStoreUnavailable.
* "memory" - in-process store for development and tests (refused in production).
* "qdrant" - Qdrant over its REST API with httpx (no extra client dependency).

Tenant isolation: `search` and `delete_document` take a mandatory `gym_id` that is always
added as a `must` filter - there is no way to query without it. Points carry ids and
metadata only (gym, document, chunk index, category, audience, page), never chunk text;
callers re-check every hit against PostgreSQL (see app.services.knowledge).
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import Settings


class VectorStoreError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class VectorStoreUnavailable(VectorStoreError):
    def __init__(self, message: str = "The vector store is not configured on this server.") -> None:
        super().__init__("vector_store_unavailable", message)


@dataclass(frozen=True, slots=True)
class VectorPoint:
    id: uuid.UUID
    vector: list[float]
    gym_id: uuid.UUID
    document_id: uuid.UUID
    chunk_index: int
    category: str
    audience: str
    page: int | None

    def payload(self) -> dict[str, Any]:
        return {
            "gym_id": str(self.gym_id),
            "document_id": str(self.document_id),
            "chunk_index": self.chunk_index,
            "category": self.category,
            "audience": self.audience,
            "page": self.page,
        }


@dataclass(frozen=True, slots=True)
class VectorHit:
    id: uuid.UUID
    score: float
    gym_id: uuid.UUID
    document_id: uuid.UUID
    chunk_index: int


@dataclass(frozen=True, slots=True)
class SearchFilter:
    gym_id: uuid.UUID
    audiences: tuple[str, ...]
    categories: tuple[str, ...] = ()
    document_ids: tuple[uuid.UUID, ...] = ()


class VectorStore(Protocol):
    name: str

    @property
    def configured(self) -> bool: ...

    async def upsert(self, points: list[VectorPoint]) -> None: ...

    async def delete_document(self, *, gym_id: uuid.UUID, document_id: uuid.UUID) -> None: ...

    async def search(
        self, vector: list[float], *, where: SearchFilter, limit: int
    ) -> list[VectorHit]: ...


def _hit(point_id: Any, score: float, payload: dict[str, Any]) -> VectorHit:
    return VectorHit(
        id=uuid.UUID(str(point_id)),
        score=float(score),
        gym_id=uuid.UUID(str(payload["gym_id"])),
        document_id=uuid.UUID(str(payload["document_id"])),
        chunk_index=int(payload["chunk_index"]),
    )


class DisabledVectorStore:
    name = "disabled"

    @property
    def configured(self) -> bool:
        return False

    async def upsert(self, points: list[VectorPoint]) -> None:
        raise VectorStoreUnavailable()

    async def delete_document(self, *, gym_id: uuid.UUID, document_id: uuid.UUID) -> None:
        raise VectorStoreUnavailable()

    async def search(
        self, vector: list[float], *, where: SearchFilter, limit: int
    ) -> list[VectorHit]:
        raise VectorStoreUnavailable()


class MemoryVectorStore:
    """In-process store with the same filter semantics as the Qdrant implementation."""

    name = "memory"

    def __init__(self) -> None:
        self.points: dict[uuid.UUID, tuple[list[float], dict[str, Any]]] = {}

    @property
    def configured(self) -> bool:
        return True

    async def upsert(self, points: list[VectorPoint]) -> None:
        for point in points:
            self.points[point.id] = (list(point.vector), point.payload())

    async def delete_document(self, *, gym_id: uuid.UUID, document_id: uuid.UUID) -> None:
        for point_id, (_, payload) in list(self.points.items()):
            if payload["gym_id"] == str(gym_id) and payload["document_id"] == str(document_id):
                del self.points[point_id]

    async def search(
        self, vector: list[float], *, where: SearchFilter, limit: int
    ) -> list[VectorHit]:
        def matches(payload: dict[str, Any]) -> bool:
            return (
                payload["gym_id"] == str(where.gym_id)
                and payload["audience"] in where.audiences
                and (not where.categories or payload["category"] in where.categories)
                and (
                    not where.document_ids
                    or payload["document_id"] in {str(d) for d in where.document_ids}
                )
            )

        scored = [
            _hit(point_id, _cosine(vector, stored), payload)
            for point_id, (stored, payload) in self.points.items()
            if matches(payload)
        ]
        scored.sort(key=lambda hit: hit.score, reverse=True)
        return scored[:limit]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def qdrant_filter(where: SearchFilter) -> dict[str, Any]:
    must: list[dict[str, Any]] = [
        {"key": "gym_id", "match": {"value": str(where.gym_id)}},
        {"key": "audience", "match": {"any": list(where.audiences)}},
    ]
    if where.categories:
        must.append({"key": "category", "match": {"any": list(where.categories)}})
    if where.document_ids:
        must.append({"key": "document_id", "match": {"any": [str(d) for d in where.document_ids]}})
    return {"must": must}


class QdrantVectorStore:
    name = "qdrant"
    _INDEXED_FIELDS = ("gym_id", "document_id", "audience", "category")

    def __init__(
        self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._collection = settings.qdrant_collection
        self._ready = False

    @property
    def configured(self) -> bool:
        return bool(self._settings.qdrant_url)

    async def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        base = self._settings.qdrant_url
        if not base:
            raise VectorStoreUnavailable("The Qdrant vector store needs QDRANT_URL to be set.")
        headers = {}
        if self._settings.qdrant_api_key is not None:
            headers["api-key"] = self._settings.qdrant_api_key.get_secret_value()
        try:
            async with httpx.AsyncClient(
                base_url=base.rstrip("/"),
                transport=self._transport,
                timeout=self._settings.knowledge_request_timeout_seconds,
            ) as client:
                response = await client.request(method, path, json=body, headers=headers)
        except httpx.TimeoutException as exc:
            raise VectorStoreError(
                "vector_store_timeout", "The vector store timed out.", retryable=True
            ) from exc
        except httpx.HTTPError as exc:
            raise VectorStoreError(
                "vector_store_unreachable", "The vector store is unreachable.", retryable=True
            ) from exc
        if response.status_code == 404 and method == "GET":
            return None
        if response.status_code >= 300:
            code = response.status_code
            raise VectorStoreError(
                f"vector_store_http_{code}",
                "The vector store returned an error.",
                retryable=code == 429 or code >= 500,
            )
        try:
            return response.json().get("result")
        except ValueError as exc:
            raise VectorStoreError("vector_store_bad_response", "Unexpected response.") from exc

    async def _ensure_collection(self) -> None:
        if self._ready:
            return
        path = f"/collections/{self._collection}"
        info = await self._call("GET", path)
        size = self._settings.embedding_dimensions
        if info is None:
            await self._call("PUT", path, {"vectors": {"size": size, "distance": "Cosine"}})
            for field in self._INDEXED_FIELDS:
                await self._call(
                    "PUT",
                    f"{path}/index?wait=true",
                    {"field_name": field, "field_schema": "keyword"},
                )
        else:
            existing = (
                info.get("config", {}).get("params", {}).get("vectors", {}).get("size")
                if isinstance(info, dict)
                else None
            )
            if existing is not None and int(existing) != size:
                raise VectorStoreError(
                    "vector_dimension_mismatch",
                    "The Qdrant collection uses a different vector size than EMBEDDING_DIMENSIONS.",
                )
        self._ready = True

    async def upsert(self, points: list[VectorPoint]) -> None:
        if not points:
            return
        await self._ensure_collection()
        body = {
            "points": [
                {"id": str(p.id), "vector": p.vector, "payload": p.payload()} for p in points
            ]
        }
        await self._call("PUT", f"/collections/{self._collection}/points?wait=true", body)

    async def delete_document(self, *, gym_id: uuid.UUID, document_id: uuid.UUID) -> None:
        await self._ensure_collection()
        body = {
            "filter": {
                "must": [
                    {"key": "gym_id", "match": {"value": str(gym_id)}},
                    {"key": "document_id", "match": {"value": str(document_id)}},
                ]
            }
        }
        await self._call("POST", f"/collections/{self._collection}/points/delete?wait=true", body)

    async def search(
        self, vector: list[float], *, where: SearchFilter, limit: int
    ) -> list[VectorHit]:
        await self._ensure_collection()
        body = {
            "vector": vector,
            "filter": qdrant_filter(where),
            "limit": limit,
            "with_payload": True,
        }
        result = await self._call("POST", f"/collections/{self._collection}/points/search", body)
        try:
            return [_hit(item["id"], item["score"], item["payload"]) for item in result or []]
        except (KeyError, TypeError, ValueError) as exc:
            raise VectorStoreError("vector_store_bad_response", "Unexpected response.") from exc


def build_vector_store(
    settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
) -> VectorStore:
    if settings.vector_store == "memory":
        return MemoryVectorStore()
    if settings.vector_store == "qdrant":
        return QdrantVectorStore(settings, transport=transport)
    return DisabledVectorStore()
