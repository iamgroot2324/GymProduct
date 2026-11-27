from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RequestMeta:
    """Request facts recorded on sessions and audit events (never secrets)."""

    ip_address: str | None = None
    user_agent: str | None = None
    request_id: str | None = None
