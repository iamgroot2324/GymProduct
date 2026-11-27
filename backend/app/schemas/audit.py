from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel


class AuditActorOut(BaseModel):
    id: uuid.UUID
    full_name: str


class AuditLogOut(BaseModel):
    """Audit entry as exposed to gym managers. IP addresses and user agents are retained
    for security investigations but deliberately not exposed through the API."""

    id: uuid.UUID
    occurred_at: datetime
    action: str
    actor: AuditActorOut | None
    target_type: str | None
    target_id: str | None
    details: dict[str, Any]
