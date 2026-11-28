from __future__ import annotations

import importlib.util
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from typing import Any

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.config import BACKEND_DIR
from app.main import create_app
from tests.integration.helpers import owner_engine
from tests.settings import OWNER_DATABASE_URL, REDIS_URL, make_settings

_TABLES = (
    "audit_logs",
    "refresh_tokens",
    "auth_sessions",
    "staff_invitations",
    "gym_memberships",
    "gyms",
    "organizations",
    "users",
)

ApiFactory = Callable[..., Awaitable[tuple[FastAPI, AsyncClient]]]


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    """Rebuild the test schema from migrations once per run (exercises downgrade too)."""
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.attributes["database_url"] = OWNER_DATABASE_URL
    config.attributes["configure_logging"] = False
    command.downgrade(config, "base")
    command.upgrade(config, "head")


def _system_exercise_seed() -> tuple[Any, list[dict[str, Any]]]:
    """Migration 0005's seed (the single source of the system exercise list)."""
    path = next((BACKEND_DIR / "alembic" / "versions").glob("*_0005_training_*.py"))
    spec = importlib.util.spec_from_file_location("_migration_0005", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.system_exercises_table(), module.SYSTEM_EXERCISES


_EXERCISE_TABLE, _SYSTEM_EXERCISES = _system_exercise_seed()


@pytest_asyncio.fixture(autouse=True)
async def clean_state() -> AsyncIterator[None]:
    engine = owner_engine()
    async with engine.begin() as connection:
        # TRUNCATE ... CASCADE also empties `exercises` (it references gyms), including the
        # shared system exercises seeded by migration 0005, so they are restored here.
        await connection.execute(text(f"TRUNCATE {', '.join(_TABLES)} CASCADE"))
        await connection.execute(
            pg_insert(_EXERCISE_TABLE).values(_SYSTEM_EXERCISES).on_conflict_do_nothing()
        )
    await engine.dispose()
    redis = Redis.from_url(REDIS_URL)
    await redis.flushdb()
    await redis.aclose()
    yield


@pytest_asyncio.fixture
async def make_api() -> AsyncIterator[ApiFactory]:
    """Build an app (with its own settings overrides) and a client bound to it."""
    async with AsyncExitStack() as stack:

        async def factory(**overrides: Any) -> tuple[FastAPI, AsyncClient]:
            transport = overrides.pop("gateway_transport", None)
            app = create_app(make_settings(**overrides))
            # Simulated payment-provider HTTP (never the real network) for gateway tests.
            app.state.gateway_transport = transport
            manager = await stack.enter_async_context(LifespanManager(app))
            client = await stack.enter_async_context(
                AsyncClient(transport=ASGITransport(app=manager.app), base_url="http://testserver")
            )
            return app, client

        yield factory


@pytest_asyncio.fixture
async def client(make_api: ApiFactory) -> AsyncClient:
    _, api_client = await make_api()
    return api_client
