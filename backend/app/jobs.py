"""Background jobs (run by Celery; plain async functions so they are easy to test).

The worker connects as the same least-privileged role as the API. It lists active gyms via
the SECURITY DEFINER function app_active_gym_ids() and then works on one gym at a time with
that gym's RLS context, so it cannot read across tenants either.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.session import create_engine, create_session_factory, set_rls_context
from app.models import Gym
from app.services import billing
from app.services.attendance import auto_close_stale, purge_unused_credentials
from app.services.email import EmailSender, build_email_sender
from app.services.gateways import build_gateways
from app.services.notify import run_training_reminders
from app.services.online_payments import reconcile_gym
from app.services.reminders import _deliver_emails, run_gym_reminders

logger = logging.getLogger(__name__)


async def _gym_ids(session_factory: async_sessionmaker[AsyncSession]) -> list[uuid.UUID]:
    async with session_factory() as db:
        return list((await db.execute(text("SELECT app_active_gym_ids()"))).scalars())


async def _for_each_gym(
    session_factory: async_sessionmaker[AsyncSession], work: Any
) -> dict[str, dict[str, int]]:
    results: dict[str, dict[str, int]] = {}
    for gym_id in await _gym_ids(session_factory):
        async with session_factory() as db:
            await set_rls_context(db, gym_id=gym_id)
            gym = await db.scalar(select(Gym).where(Gym.id == gym_id))
            if gym is None:
                continue
            try:
                results[str(gym_id)] = await work(db, gym)
            except Exception:
                # One gym's failure must not stop the others; the task is retried for errors
                # that escape entirely (e.g. database unavailable).
                logger.exception("Background job failed for gym %s", gym_id)
                await db.rollback()
    return results


async def run_reminders(
    settings: Settings, *, engine: AsyncEngine | None = None, sender: EmailSender | None = None
) -> dict[str, dict[str, int]]:
    own_engine = engine is None
    engine = engine or create_engine(settings)
    session_factory = create_session_factory(engine)
    email_sender = sender if sender is not None else build_email_sender(settings)
    try:
        return await _for_each_gym(
            session_factory, lambda db, gym: run_gym_reminders(db, gym=gym, sender=email_sender)
        )
    finally:
        if own_engine:
            await engine.dispose()


async def reconcile_online_payments(
    settings: Settings,
    *,
    engine: AsyncEngine | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, dict[str, int]]:
    gateways = build_gateways(settings, transport)
    if not any(g.configured for g in gateways.values()):
        return {}
    own_engine = engine is None
    engine = engine or create_engine(settings)
    session_factory = create_session_factory(engine)
    try:
        return await _for_each_gym(
            session_factory, lambda db, gym: reconcile_gym(db, gym=gym, gateways=gateways)
        )
    finally:
        if own_engine:
            await engine.dispose()


async def attendance_maintenance(
    settings: Settings, *, engine: AsyncEngine | None = None
) -> dict[str, dict[str, int]]:
    """Close visits left open longer than ATTENDANCE_AUTO_CLOSE_HOURS (without inventing a
    check-out time) and delete never-used, long-expired QR credentials."""
    own_engine = engine is None
    engine = engine or create_engine(settings)
    session_factory = create_session_factory(engine)

    async def work(db: AsyncSession, gym: Gym) -> dict[str, int]:
        closed = await auto_close_stale(
            db, gym_id=gym.id, auto_close_hours=settings.attendance_auto_close_hours
        )
        purged = await purge_unused_credentials(db, gym_id=gym.id)
        return {"auto_closed": closed, "credentials_purged": purged}

    try:
        return await _for_each_gym(session_factory, work)
    finally:
        if own_engine:
            await engine.dispose()


async def training_notifications(
    settings: Settings,
    *,
    engine: AsyncEngine | None = None,
    sender: EmailSender | None = None,
    now: datetime | None = None,
) -> dict[str, dict[str, int]]:
    """Milestone 5 reminders (sessions, attendance outcome, workouts, membership expiry for the
    member app, payment confirmations), then delivery of pending emails. Deduplicated, so
    running every few minutes is safe."""
    own_engine = engine is None
    engine = engine or create_engine(settings)
    session_factory = create_session_factory(engine)
    email_sender = sender if sender is not None else build_email_sender(settings)

    async def work(db: AsyncSession, gym: Gym) -> dict[str, int]:
        counts = await run_training_reminders(db, gym=gym, now=now)
        if (await billing.get_settings(db, gym.id)).email_reminders_enabled:
            counts.update(await _deliver_emails(db, gym, email_sender))
            await db.commit()
        return counts

    try:
        return await _for_each_gym(session_factory, work)
    finally:
        if own_engine:
            await engine.dispose()


async def ai_generate_reply(
    settings: Settings,
    *,
    gym_id: uuid.UUID,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    engine: AsyncEngine | None = None,
    embedder: Any = None,
    store: Any = None,
) -> bool:
    """Milestone 6: produce the assistant reply for one user message (idempotent). Runs with
    that gym's and user's RLS context, like the API request that queued it."""
    from app.ai.providers import build_provider
    from app.services.ai import generate_reply

    own_engine = engine is None
    engine = engine or create_engine(settings)
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as db:
            await set_rls_context(db, gym_id=gym_id, user_id=user_id)
            reply = await generate_reply(
                db,
                settings=settings,
                provider=build_provider(settings),
                gym_id=gym_id,
                user_id=user_id,
                message_id=message_id,
                embedder=embedder,  # fitness coach retrieval (built from settings if None)
                store=store,
            )
            return reply is not None
    finally:
        if own_engine:
            await engine.dispose()


async def ai_maintenance(
    settings: Settings, *, engine: AsyncEngine | None = None
) -> dict[str, dict[str, int]]:
    """Milestone 6: delete expired temporary AI conversations (users without history consent)."""
    from app.services.ai import purge_expired

    own_engine = engine is None
    engine = engine or create_engine(settings)
    session_factory = create_session_factory(engine)

    async def work(db: AsyncSession, gym: Gym) -> dict[str, int]:
        return {"conversations_purged": await purge_expired(db)}

    try:
        return await _for_each_gym(session_factory, work)
    finally:
        if own_engine:
            await engine.dispose()


async def knowledge_process_document(
    settings: Settings,
    *,
    gym_id: uuid.UUID,
    document_id: uuid.UUID,
    engine: AsyncEngine | None = None,
    embedder: Any = None,
    store: Any = None,
) -> Any:
    """Milestone 6 Stage 2: extract, chunk, embed and index one knowledge document with that
    gym's RLS context (idempotent; returns a ProcessOutcome)."""
    from app.ai.embeddings import build_embedder
    from app.ai.vector_store import build_vector_store
    from app.services.knowledge import process_document

    own_engine = engine is None
    engine = engine or create_engine(settings)
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as db:
            await set_rls_context(db, gym_id=gym_id)
            return await process_document(
                db,
                settings=settings,
                embedder=embedder or build_embedder(settings),
                store=store or build_vector_store(settings),
                gym_id=gym_id,
                document_id=document_id,
            )
    finally:
        if own_engine:
            await engine.dispose()


async def knowledge_delete_vectors(
    settings: Settings, *, gym_id: uuid.UUID, document_id: uuid.UUID, store: Any = None
) -> None:
    """Milestone 6 Stage 2: remove a deleted document's vectors (filtered by gym AND document)."""
    from app.ai.vector_store import build_vector_store

    await (store or build_vector_store(settings)).delete_document(
        gym_id=gym_id, document_id=document_id
    )
