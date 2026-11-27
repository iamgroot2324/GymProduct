"""Async engine/session factories and PostgreSQL row-level-security (RLS) context.

Tenant isolation has two layers:

1. Application layer - every gym-scoped query filters by the gym resolved from the
   caller's membership (see `app.api.deps.get_gym_context`).
2. Database layer - RLS policies (see the initial Alembic migration) only expose rows
   whose `gym_id` matches the transaction-local setting `app.current_gym_id`, or rows
   belonging to `app.current_user_id` where appropriate.

The settings are applied with `set_config(..., is_local => true)`, so they last for one
transaction only and can never leak to another request through the connection pool.
They are re-applied automatically at the start of every transaction a session opens.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session, SessionTransaction

from app.core.config import Settings

RLS_USER_ID: Final = "rls_user_id"
RLS_GYM_ID: Final = "rls_gym_id"
RLS_INVITATION_TOKEN_HASH: Final = "rls_invitation_token_hash"  # noqa: S105 - dict key
RLS_GATEWAY_REFERENCE: Final = "rls_gateway_reference"

_SET_RLS_CONTEXT = text(
    "SELECT set_config('app.current_user_id', :user_id, true), "
    "set_config('app.current_gym_id', :gym_id, true), "
    "set_config('app.invitation_token_hash', :invitation_token_hash, true), "
    "set_config('app.gateway_reference', :gateway_reference, true)"
)

_UNSET: Any = object()


class TenantAwareSession(Session):
    """Sync session class underlying our AsyncSessions; carries RLS context in `.info`."""


def _rls_params(info: dict[Any, Any]) -> dict[str, str] | None:
    user_id = info.get(RLS_USER_ID)
    gym_id = info.get(RLS_GYM_ID)
    token_hash = info.get(RLS_INVITATION_TOKEN_HASH)
    gateway_reference = info.get(RLS_GATEWAY_REFERENCE)
    if user_id is None and gym_id is None and token_hash is None and gateway_reference is None:
        return None
    return {
        "user_id": str(user_id) if user_id else "",
        "gym_id": str(gym_id) if gym_id else "",
        "invitation_token_hash": token_hash or "",
        "gateway_reference": gateway_reference or "",
    }


@event.listens_for(TenantAwareSession, "after_begin")
def _apply_rls_context_on_begin(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    params = _rls_params(session.info)
    if params is not None:
        connection.execute(_SET_RLS_CONTEXT, params)


async def set_rls_context(
    session: AsyncSession,
    *,
    user_id: uuid.UUID | None = _UNSET,
    gym_id: uuid.UUID | None = _UNSET,
    invitation_token_hash: str | None = _UNSET,
    gateway_reference: str | None = _UNSET,
) -> None:
    """Update the RLS context for this session, applying it to the open transaction now
    and to every transaction the session begins later."""
    if user_id is not _UNSET:
        session.info[RLS_USER_ID] = user_id
    if gym_id is not _UNSET:
        session.info[RLS_GYM_ID] = gym_id
    if invitation_token_hash is not _UNSET:
        session.info[RLS_INVITATION_TOKEN_HASH] = invitation_token_hash
    if gateway_reference is not _UNSET:
        session.info[RLS_GATEWAY_REFERENCE] = gateway_reference
    if session.in_transaction():
        params = _rls_params(session.info) or {
            "user_id": "",
            "gym_id": "",
            "invitation_token_hash": "",
            "gateway_reference": "",
        }
        await session.execute(_SET_RLS_CONTEXT, params)


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
        echo=settings.db_echo,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        engine,
        expire_on_commit=False,  # avoid implicit lazy refreshes (not allowed in async code)
        sync_session_class=TenantAwareSession,
    )
