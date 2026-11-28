"""LLM provider abstraction (Milestone 6 foundation).

Providers implement one async call: `complete(request) -> LlmResult`. They never see database
rows - callers pass only the minimal text needed (see app.services.ai). Selection comes from
settings (AI_PROVIDER), never from client input:

* "disabled" (default) - every call raises AiUnavailable; no network, no cost.
* "fake" - deterministic local reply for development/tests (refused in production by
  Settings); reports no token counts because none exist.
* "anthropic" - the Claude API via the official `anthropic` SDK (installed separately; not a
  Stage 1 dependency) with a timeout, bounded SDK retries and refusal handling.

Token counts are copied from the provider response when it reports them; otherwise None.
"""

from __future__ import annotations

import importlib
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from app.core.config import Settings


class AiProviderError(Exception):
    """A provider call failed. `code` is stable and safe to store/show; never contains keys."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class AiUnavailable(AiProviderError):
    def __init__(self, message: str = "AI features are not configured on this server.") -> None:
        super().__init__("ai_unavailable", message)


@dataclass(frozen=True, slots=True)
class LlmMessage:
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True, slots=True)
class LlmRequest:
    model: str
    system: str
    messages: list[LlmMessage]
    max_output_tokens: int


@dataclass(frozen=True, slots=True)
class LlmResult:
    text: str
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int | None = None
    refused: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


class LlmProvider(Protocol):
    name: str

    @property
    def configured(self) -> bool: ...

    async def complete(self, request: LlmRequest) -> LlmResult: ...


class DisabledProvider:
    name = "disabled"

    @property
    def configured(self) -> bool:
        return False

    async def complete(self, request: LlmRequest) -> LlmResult:
        raise AiUnavailable()


class FakeProvider:
    """Deterministic, offline provider for development and tests (no tokens, no cost)."""

    name = "fake"

    @property
    def configured(self) -> bool:
        return True

    async def complete(self, request: LlmRequest) -> LlmResult:
        last = next((m.content for m in reversed(request.messages) if m.role == "user"), "")
        preview = " ".join(last.split())[:200]
        return LlmResult(
            text=f"[Test AI reply] You said: {preview}",
            provider=self.name,
            model=request.model,
            latency_ms=0,
        )


class AnthropicProvider:
    """Claude through the official SDK. Imported lazily so the dependency stays optional."""

    name = "anthropic"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: Any = None

    @property
    def configured(self) -> bool:
        return self.unavailable_reason is None

    @property
    def unavailable_reason(self) -> str | None:
        """Why the provider cannot be used (None when it can). Safe to show; no secrets."""
        if _sdk() is None:
            return (
                "The Anthropic provider needs the official 'anthropic' Python package, which "
                "is not installed. Install the backend requirements (pip install -r "
                "requirements.txt)."
            )
        if self._settings.anthropic_api_key is None:
            return "The Anthropic provider needs ANTHROPIC_API_KEY to be set."
        return None

    def _get_client(self) -> Any:
        reason = self.unavailable_reason
        if reason is not None:
            raise AiUnavailable(reason)
        sdk = _sdk()
        key = self._settings.anthropic_api_key
        if sdk is None or key is None:  # pragma: no cover - excluded by unavailable_reason
            raise AiUnavailable()
        if self._client is None:
            self._client = sdk.AsyncAnthropic(
                api_key=key.get_secret_value(),
                timeout=self._settings.ai_request_timeout_seconds,
                max_retries=self._settings.ai_max_retries,
            )
        return self._client

    async def complete(self, request: LlmRequest) -> LlmResult:
        sdk = _sdk()
        client = self._get_client()
        started = time.monotonic()
        try:
            response = await client.messages.create(
                model=request.model,
                max_tokens=request.max_output_tokens,
                system=request.system,
                messages=[{"role": m.role, "content": m.content} for m in request.messages],
            )
        except sdk.RateLimitError as exc:
            raise AiProviderError(
                "provider_rate_limited", "The AI provider is busy.", retryable=True
            ) from exc
        except sdk.APITimeoutError as exc:
            raise AiProviderError(
                "provider_timeout", "The AI provider timed out.", retryable=True
            ) from exc
        except sdk.APIConnectionError as exc:
            raise AiProviderError(
                "provider_unreachable", "The AI provider is unreachable.", retryable=True
            ) from exc
        except sdk.APIStatusError as exc:
            retryable = exc.status_code >= 500
            raise AiProviderError(
                f"provider_http_{exc.status_code}",
                "The AI provider returned an error.",
                retryable=retryable,
            ) from exc
        latency = int((time.monotonic() - started) * 1000)
        refused = getattr(response, "stop_reason", None) == "refusal"
        text = "".join(
            block.text for block in response.content if getattr(block, "type", "") == "text"
        )
        usage = getattr(response, "usage", None)
        return LlmResult(
            text=text,
            provider=self.name,
            model=getattr(response, "model", request.model),
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
            latency_ms=latency,
            refused=refused,
        )


def _sdk() -> Any:
    try:
        return importlib.import_module("anthropic")
    except ImportError:
        return None


def build_provider(settings: Settings) -> LlmProvider:
    if settings.ai_provider == "fake":
        return FakeProvider()
    if settings.ai_provider == "anthropic":
        return AnthropicProvider(settings)
    return DisabledProvider()
