"""PostgreSQL row-level security, tested directly as the API's runtime database role.

These tests bypass the application entirely to prove the *database* enforces tenant
isolation, even if a future query forgot its `WHERE gym_id = ...` filter.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.security import hash_opaque_token
from tests.integration.helpers import (
    Member,
    app_role_engine,
    create_owner,
    db_scalar,
    invite,
    token_from_invite_url,
)

TENANT_TABLES = ("organizations", "gyms", "gym_memberships", "staff_invitations", "audit_logs")


@pytest_asyncio.fixture
async def tenants(client: AsyncClient) -> tuple[Member, Member, str]:
    a = await create_owner(client, "alpha")
    b = await create_owner(client, "bravo")
    created = await invite(client, a.token, a.gym_id, email="invitee.a@example.com", role="trainer")
    await invite(client, b.token, b.gym_id, email="invitee.b@example.com", role="trainer")
    return a, b, token_from_invite_url(created.json()["invite_url"])


@pytest_asyncio.fixture
async def app_conn() -> AsyncIterator[AsyncConnection]:
    engine = app_role_engine()
    async with engine.connect() as connection:
        yield connection
    await engine.dispose()


async def _set(conn: AsyncConnection, name: str, value: str) -> None:
    await conn.execute(
        text("SELECT set_config(:name, :value, true)"), {"name": name, "value": value}
    )


async def _ids(conn: AsyncConnection, sql: str) -> set[uuid.UUID]:
    return set((await conn.execute(text(sql))).scalars())


async def test_runtime_role_cannot_bypass_rls(app_conn: AsyncConnection) -> None:
    role = (
        await app_conn.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        )
    ).one()
    owned = await app_conn.scalar(
        text(
            "SELECT count(*) FROM pg_tables "
            "WHERE schemaname = 'public' AND tableowner = current_user"
        )
    )
    assert (role.rolsuper, role.rolbypassrls, owned) == (False, False, 0)


async def test_tenant_rows_are_invisible_without_context(
    tenants: tuple[Member, Member, str], app_conn: AsyncConnection
) -> None:
    for table in TENANT_TABLES:
        assert await db_scalar(f"SELECT count(*) FROM {table}") > 0, table  # data exists...
        assert await app_conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0, (
            table
        )  # ...but hidden


async def test_gym_context_exposes_only_that_gym(
    tenants: tuple[Member, Member, str], app_conn: AsyncConnection
) -> None:
    a, _, _ = tenants
    async with app_conn.begin():
        await _set(app_conn, "app.current_gym_id", a.gym_id)
        expected = {uuid.UUID(a.gym_id)}
        assert await _ids(app_conn, "SELECT id FROM gyms") == expected
        assert await _ids(app_conn, "SELECT gym_id FROM gym_memberships") == expected
        assert await _ids(app_conn, "SELECT gym_id FROM staff_invitations") == expected
        assert await _ids(app_conn, "SELECT gym_id FROM audit_logs") == expected


async def test_user_context_exposes_only_own_memberships(
    tenants: tuple[Member, Member, str], app_conn: AsyncConnection
) -> None:
    a, _, _ = tenants
    async with app_conn.begin():
        await _set(app_conn, "app.current_user_id", a.user_id)
        assert await _ids(app_conn, "SELECT gym_id FROM gym_memberships") == {uuid.UUID(a.gym_id)}
        assert await _ids(app_conn, "SELECT id FROM gyms") == {uuid.UUID(a.gym_id)}
        assert await app_conn.scalar(text("SELECT count(*) FROM staff_invitations")) == 0


async def test_context_is_transaction_local(
    tenants: tuple[Member, Member, str], app_conn: AsyncConnection
) -> None:
    a, _, _ = tenants
    async with app_conn.begin():
        await _set(app_conn, "app.current_gym_id", a.gym_id)
        assert await app_conn.scalar(text("SELECT count(*) FROM gyms")) == 1
    # A pooled connection reused by the next request starts with no tenant context.
    async with app_conn.begin():
        assert await app_conn.scalar(text("SELECT count(*) FROM gyms")) == 0


async def test_cross_tenant_writes_are_blocked(
    tenants: tuple[Member, Member, str], app_conn: AsyncConnection
) -> None:
    a, b, _ = tenants
    transaction = await app_conn.begin()
    await _set(app_conn, "app.current_gym_id", a.gym_id)
    hijack = await app_conn.execute(
        text("UPDATE gyms SET name = 'Hijacked' WHERE id = :id"), {"id": b.gym_id}
    )
    wipe = await app_conn.execute(
        text("DELETE FROM gym_memberships WHERE gym_id = :id"), {"id": b.gym_id}
    )
    assert (hijack.rowcount, wipe.rowcount) == (0, 0)
    with pytest.raises(DBAPIError, match="row-level security"):
        await app_conn.execute(
            text(
                "INSERT INTO gym_memberships "
                "(id, gym_id, user_id, role, status, created_at, updated_at) "
                "VALUES (gen_random_uuid(), :gym, :user, 'manager', 'active', now(), now())"
            ),
            {"gym": b.gym_id, "user": a.user_id},
        )
    await transaction.rollback()
    assert await db_scalar("SELECT name FROM gyms WHERE id = :id", id=b.gym_id) == "Gym bravo"


async def test_audit_log_is_append_only(
    tenants: tuple[Member, Member, str], app_conn: AsyncConnection
) -> None:
    a, _, _ = tenants
    async with app_conn.begin():
        await _set(app_conn, "app.current_gym_id", a.gym_id)
        assert await app_conn.scalar(text("SELECT count(*) FROM audit_logs")) > 0
        updated = await app_conn.execute(text("UPDATE audit_logs SET action = 'tampered'"))
        deleted = await app_conn.execute(text("DELETE FROM audit_logs"))
        assert (updated.rowcount, deleted.rowcount) == (0, 0)
    with pytest.raises(DBAPIError, match="permission denied"):
        async with app_conn.begin():
            await app_conn.execute(text("TRUNCATE audit_logs"))


async def test_invitation_is_visible_only_to_its_token_holder(
    tenants: tuple[Member, Member, str], app_conn: AsyncConnection
) -> None:
    _, _, raw_token = tenants
    async with app_conn.begin():
        await _set(app_conn, "app.invitation_token_hash", hash_opaque_token("not-the-token"))
        assert await app_conn.scalar(text("SELECT count(*) FROM staff_invitations")) == 0
        await _set(app_conn, "app.invitation_token_hash", hash_opaque_token(raw_token))
        rows = (await app_conn.execute(text("SELECT email FROM staff_invitations"))).scalars().all()
        assert rows == ["invitee.a@example.com"]
