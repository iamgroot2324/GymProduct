"""Embedding provider abstraction (Milestone 6, Stage 2).

Selected from settings only (EMBEDDING_PROVIDER), never from client input:

* "disabled" (default) - every call raises EmbeddingUnavailable; no network, no cost.
* "fake" - deterministic offline vectors (feature hashing of words) for development and
  tests; similar texts get similar vectors, so retrieval can be tested end to end.
  Refused in production by Settings.
* "voyage" - Voyage AI embeddings REST API over httpx (no extra SDK), needs VOYAGE_API_KEY.

Errors carry a stable, secret-free `code` and a `retryable` flag (rate limits, timeouts and
5xx are retryable; configuration and 4xx errors are not).
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any, Literal, Protocol

import httpx

from app.core.config import Settings

InputType = Literal["document", "query"]
VOYAGE_URL = "https://api.voyageai.com/v1/embeddings"
_WORD = re.compile(r"[a-z0-9]+")


class EmbeddingError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class EmbeddingUnavailable(EmbeddingError):
    def __init__(self, message: str = "Embeddings are not configured on this server.") -> None:
        super().__init__("embeddings_unavailable", message)


class EmbeddingProvider(Protocol):
    name: str
    model: str
    dimensions: int

    @property
    def configured(self) -> bool: ...

    async def embed(self, texts: list[str], *, input_type: InputType) -> list[list[float]]: ...


class DisabledEmbeddings:
    name = "disabled"
    model = "none"

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    @property
    def configured(self) -> bool:
        return False

    async def embed(self, texts: list[str], *, input_type: InputType) -> list[list[float]]:
        raise EmbeddingUnavailable()


class FakeEmbeddings:
    """Offline, deterministic bag-of-words hashing vectors (unit length)."""

    name = "fake"
    model = "fake-hash-v1"

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    @property
    def configured(self) -> bool:
        return True

    def vector(self, text: str) -> list[float]:
        values = [0.0] * self.dimensions
        for word in _WORD.findall(text.lower()):
            digest = hashlib.blake2b(word.encode(), digest_size=8).digest()
            slot = int.from_bytes(digest[:4], "big") % self.dimensions
            values[slot] += 1.0 if digest[4] & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in values))
        if norm == 0:
            values[0] = 1.0
            return values
        return [v / norm for v in values]

    async def embed(self, texts: list[str], *, input_type: InputType) -> list[list[float]]:
        return [self.vector(text) for text in texts]


class VoyageEmbeddings:
    name = "voyage"

    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None):
        self._settings = settings
        self._transport = transport
        self.model = settings.embedding_model
        self.dimensions = settings.embedding_dimensions

    @property
    def configured(self) -> bool:
        return self._settings.voyage_api_key is not None

    async def embed(self, texts: list[str], *, input_type: InputType) -> list[list[float]]:
        key = self._settings.voyage_api_key
        if key is None:
            raise EmbeddingUnavailable("The Voyage provider needs VOYAGE_API_KEY to be set.")
        if not texts:
            return []
        body: dict[str, Any] = {
            "input": texts,
            "model": self.model,
            "input_type": input_type,
            "output_dimension": self.dimensions,
        }
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=self._settings.knowledge_request_timeout_seconds
            ) as client:
                response = await client.post(
                    VOYAGE_URL,
                    json=body,
                    headers={"Authorization": f"Bearer {key.get_secret_value()}"},
                )
        except httpx.TimeoutException as exc:
            raise EmbeddingError(
                "embeddings_timeout", "The embedding provider timed out.", retryable=True
            ) from exc
        except httpx.HTTPError as exc:
            raise EmbeddingError(
                "embeddings_unreachable", "The embedding provider is unreachable.", retryable=True
            ) from exc
        if response.status_code != 200:
            code = response.status_code
            raise EmbeddingError(
                f"embeddings_http_{code}",
                "The embedding provider returned an error.",
                retryable=code == 429 or code >= 500,
            )
        try:
            data = sorted(response.json()["data"], key=lambda item: item["index"])
            vectors = [[float(v) for v in item["embedding"]] for item in data]
        except (ValueError, KeyError, TypeError) as exc:
            raise EmbeddingError(
                "embeddings_bad_response", "Unexpected embedding response."
            ) from exc
        if len(vectors) != len(texts) or any(len(v) != self.dimensions for v in vectors):
            raise EmbeddingError(
                "embeddings_bad_response", "Embedding count or size did not match the request."
            )
        return vectors


def build_embedder(
    settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
) -> EmbeddingProvider:
    if settings.embedding_provider == "fake":
        return FakeEmbeddings(settings.embedding_dimensions)
    if settings.embedding_provider == "voyage":
        return VoyageEmbeddings(settings, transport=transport)
    return DisabledEmbeddings(settings.embedding_dimensions)
