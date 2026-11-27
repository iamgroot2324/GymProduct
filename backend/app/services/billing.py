"""Per-gym billing settings and atomic document numbering."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestMeta
from app.models import AuditAction, BillingSettings
from app.services.audit import record_audit_event
from app.services.tenancy import GymContext


async def get_settings(
    db: AsyncSession, gym_id: uuid.UUID, *, for_update: bool = False
) -> BillingSettings:
    """Load the gym's billing settings, creating defaults on first use."""
    stmt = select(BillingSettings).where(BillingSettings.gym_id == gym_id)
    if for_update:
        stmt = stmt.with_for_update()
    settings = await db.scalar(stmt)
    if settings is None:
        await db.execute(
            text(
                "INSERT INTO gym_billing_settings (gym_id, updated_at) VALUES (:gym_id, now()) "
                "ON CONFLICT (gym_id) DO NOTHING"
            ),
            {"gym_id": gym_id},
        )
        settings = await db.scalar(stmt.execution_options(populate_existing=True))
        assert settings is not None  # noqa: S101 - just inserted under the same RLS context
    return settings


async def next_number(db: AsyncSession, gym_id: uuid.UUID, kind: str) -> str:
    """Allocate the next invoice or receipt number. The UPDATE row-locks the settings row until
    commit, so concurrent allocations in one gym never collide."""
    await get_settings(db, gym_id)
    column, prefix = (
        ("invoice_seq", "invoice_prefix")
        if kind == "invoice"
        else ("receipt_seq", "receipt_prefix")
    )
    row = (
        await db.execute(
            text(
                f"UPDATE gym_billing_settings SET {column} = {column} + 1 "  # noqa: S608 - fixed names
                f"WHERE gym_id = :gym_id RETURNING {column}, {prefix}"
            ),
            {"gym_id": gym_id},
        )
    ).one()
    return f"{row[1]}{int(row[0]):06d}"


async def update_settings(
    db: AsyncSession, *, ctx: GymContext, changes: dict[str, Any], meta: RequestMeta
) -> BillingSettings:
    settings = await get_settings(db, ctx.gym.id, for_update=True)
    changed = sorted(name for name, value in changes.items() if getattr(settings, name) != value)
    for name in changed:
        setattr(settings, name, changes[name])
    if changed:
        record_audit_event(
            db,
            action=AuditAction.BILLING_SETTINGS_UPDATED,
            meta=meta,
            actor_user_id=ctx.user.id,
            gym_id=ctx.gym.id,
            target_type="gym_billing_settings",
            target_id=ctx.gym.id,
            details={"fields": changed},
        )
        await db.commit()
    return settings
