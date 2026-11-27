"""Audit trail helpers. Events are added to the caller's transaction so an audit record
exists if and only if the audited change was committed."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.models import AuditAction, AuditLog, User


def record_audit_event(
    db: AsyncSession,
    *,
    action: AuditAction,
    meta: RequestMeta | None = None,
    actor_user_id: uuid.UUID | None = None,
    gym_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    entry = AuditLog(
        id=uuid.uuid4(),
        action=action.value,
        actor_user_id=actor_user_id,
        gym_id=gym_id,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        ip_address=meta.ip_address if meta else None,
        user_agent=meta.user_agent if meta else None,
        request_id=meta.request_id if meta else None,
        details=details or {},
    )
    db.add(entry)
    return entry


async def list_gym_audit_logs(
    db: AsyncSession, *, gym_id: uuid.UUID, limit: int, offset: int
) -> tuple[list[tuple[AuditLog, User | None]], int]:
    total = await db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.gym_id == gym_id)
    )
    rows = (
        await db.execute(
            select(AuditLog, User)
            .outerjoin(User, User.id == AuditLog.actor_user_id)
            .where(AuditLog.gym_id == gym_id)
            .order_by(AuditLog.occurred_at.desc(), AuditLog.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return [(log, actor) for log, actor in rows], int(total or 0)
