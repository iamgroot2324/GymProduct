from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.models import AuditAction, Gym, GymMembership, User
from app.schemas.gym import GymUpdate
from app.services.audit import record_audit_event


async def list_user_memberships(
    db: AsyncSession, *, user_id: uuid.UUID
) -> list[tuple[GymMembership, Gym]]:
    """Every gym the user belongs to (any status), alphabetically."""
    rows = (
        await db.execute(
            select(GymMembership, Gym)
            .join(Gym, Gym.id == GymMembership.gym_id)
            .where(GymMembership.user_id == user_id)
            .order_by(Gym.name, Gym.id)
        )
    ).all()
    return list(rows)


async def update_gym(
    db: AsyncSession, *, gym: Gym, actor: User, changes: GymUpdate, meta: RequestMeta
) -> Gym:
    updates: dict[str, Any] = changes.model_dump(exclude_unset=True)
    changed_fields = sorted(name for name, value in updates.items() if getattr(gym, name) != value)
    for name in changed_fields:
        setattr(gym, name, updates[name])
    if changed_fields:
        record_audit_event(
            db,
            action=AuditAction.GYM_UPDATED,
            meta=meta,
            actor_user_id=actor.id,
            gym_id=gym.id,
            target_type="gym",
            target_id=gym.id,
            details={"fields": changed_fields},
        )
        await db.commit()
    return gym
