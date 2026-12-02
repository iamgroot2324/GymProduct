"""FastAPI application factory.

Run locally with:  uvicorn app.main:create_app --factory --reload
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.middleware.cors import CORSMiddleware

from app.ai.embeddings import build_embedder
from app.ai.providers import build_provider
from app.ai.vector_store import build_vector_store
from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.rate_limit import RateLimiter
from app.db.session import create_engine, create_session_factory
from app.jobs_dispatch import dispatch_ai_reply, dispatch_knowledge_job
from app.services.email import build_email_sender
from app.services.gateways import build_gateways

logger = logging.getLogger(__name__)

_RLS_TABLES = ("gyms", "gym_memberships", "staff_invitations", "audit_logs", "organizations")


async def verify_database_role(engine: AsyncEngine, settings: Settings) -> None:
    """Row-level security is only a safety net if the runtime role cannot bypass it.
    Superusers, BYPASSRLS roles and table owners all bypass (non-forced) RLS."""
    try:
        async with engine.connect() as connection:
            role = (
                await connection.execute(
                    text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
                )
            ).one()
            owned = await connection.scalar(
                text(
                    "SELECT count(*) FROM pg_tables WHERE schemaname = 'public' "
                    "AND tablename = ANY(:tables) AND tableowner = current_user"
                ),
                {"tables": list(_RLS_TABLES)},
            )
    except Exception:
        logger.warning("Could not verify the database role at startup", exc_info=True)
        return
    if role.rolsuper or role.rolbypassrls or owned:
        message = (
            "DATABASE_URL connects as a role that bypasses row-level security "
            "(superuser, BYPASSRLS or table owner). Use the least-privileged app role."
        )
        if settings.is_production:
            raise RuntimeError(message)
        logger.warning(message)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    if settings.environment != "test":
        configure_logging(settings.log_level, json_logs=settings.environment != "development")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        redis = Redis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
            health_check_interval=30,
        )
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        app.state.redis = redis
        app.state.rate_limiter = RateLimiter(redis, enabled=settings.rate_limit_enabled)
        app.state.email_sender = build_email_sender(settings)
        # Gateways are built from environment credentials; tests inject an HTTP transport.
        app.state.gateways = build_gateways(settings, getattr(app.state, "gateway_transport", None))
        # Milestone 6: the LLM provider (from settings only) and how AI reply jobs are run.
        app.state.ai_provider = build_provider(settings)
        if getattr(app.state, "ai_dispatcher", None) is None:
            app.state.ai_dispatcher = dispatch_ai_reply
        # Milestone 6 Stage 2: knowledge base embeddings + vector store (settings only).
        app.state.embedder = build_embedder(settings)
        if getattr(app.state, "vector_store", None) is None:
            app.state.vector_store = build_vector_store(settings)
        if getattr(app.state, "knowledge_dispatcher", None) is None:
            app.state.knowledge_dispatcher = dispatch_knowledge_job
        await verify_database_role(engine, settings)
        logger.info("%s API started (environment=%s)", settings.app_name, settings.environment)
        try:
            yield
        finally:
            await redis.aclose()
            await engine.dispose()

    docs_enabled = settings.enable_api_docs
    prefix = settings.api_v1_prefix
    app = FastAPI(
        title=f"{settings.app_name} API",
        version="0.1.0",
        description="Multi-tenant gym management platform API (web and mobile).",
        lifespan=lifespan,
        openapi_url=f"{prefix}/openapi.json" if docs_enabled else None,
        docs_url=f"{prefix}/docs" if docs_enabled else None,
        swagger_ui_oauth2_redirect_url=f"{prefix}/docs/oauth2-redirect" if docs_enabled else None,
        redoc_url=None,
    )
    app.state.settings = settings

    # Order: the last middleware added is the outermost.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,  # the web client sends the HttpOnly refresh cookie
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Client-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware, enable_hsts=settings.is_production)

    register_exception_handlers(app)
    app.include_router(api_router, prefix=prefix)
    return app
