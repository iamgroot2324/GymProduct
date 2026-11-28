"""Milestone 5 schema guarantees, tested directly against PostgreSQL: RLS on the training
tables, shared system exercises, overlap exclusion for training sessions and the extended
notification constraints."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from tests.integration.helpers import (
    Member,
    app_role_engine,
    create_member,
    create_owner,
    db_execute,
    db_scalar,
)

# table -> commands the runtime role may run (migration 0005)
EXPECTED_POLICIES = {
    "trainer_profiles": {"SELECT", "INSERT", "UPDATE"},
    "trainer_photos": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "trainer_members": {"SELECT", "INSERT", "UPDATE"},
    "trainer_availability": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "trainer_time_off": {"SELECT", "INSERT", "DELETE"},
    "trainer_status_events": {"SELECT", "INSERT"},
    "exercises": {"SELECT", "INSERT", "UPDATE"},
    "workout_plans": {"SELECT", "INSERT", "UPDATE"},
    "workout_plan_versions": {"SELECT", "INSERT"},
    "workout_plan_days": {"SELECT", "INSERT"},
    "workout_plan_items": {"SELECT", "INSERT"},
    "workout_assignments": {"SELECT", "INSERT", "UPDATE"},
    "workout_assignment_events": {"SELECT", "INSERT"},
    "workout_logs": {"SELECT", "INSERT", "UPDATE"},
    "workout_exercise_logs": {"SELECT", "INSERT", "UPDATE"},
    "workout_set_logs": {"SELECT", "INSERT", "UPDATE"},
    "training_sessions": {"SELECT", "INSERT", "UPDATE"},
    "training_session_events": {"SELECT", "INSERT"},
}


@pytest_asyncio.fixture
async def app_conn() -> AsyncIterator[AsyncConnection]:
    engine = app_role_engine()
    async with engine.connect() as connection:
        yield connection
    await engine.dispose()


async def _as_gym(conn: AsyncConnection, gym_id: str) -> None:
    await conn.execute(text("SELECT set_config('app.current_gym_id', :gym, true)"), {"gym": gym_id})


async def _trainer(gym_id: str, email: str) -> str:
    trainer_id = str(uuid.uuid4())
    await db_execute(
        "INSERT INTO trainer_profiles (id, gym_id, full_name, email) "
        "VALUES (:id, :gym, 'Test Trainer', :email)",
        id=trainer_id,
        gym=gym_id,
        email=email,
    )
    return trainer_id


async def test_every_training_table_has_rls_and_expected_policies() -> None:
    for table, commands in EXPECTED_POLICIES.items():
        enabled = await db_scalar(
            "SELECT relrowsecurity FROM pg_class WHERE relname = :t AND relkind = 'r'", t=table
        )
        assert enabled is True, table
        rows = await db_scalar(
            "SELECT array_agg(cmd ORDER BY cmd) FROM pg_policies WHERE tablename = :t", t=table
        )
        assert set(rows) == commands, table


async def test_system_exercises_are_seeded_and_shared_but_read_only(
    client: AsyncClient, app_conn: AsyncConnection
) -> None:
    alpha = await create_owner(client, "alpha")
    bravo = await create_owner(client, "bravo")
    categories = await db_scalar(
        "SELECT array_agg(DISTINCT category) FROM exercises WHERE gym_id IS NULL"
    )
    assert set(categories) == {
        "chest",
        "back",
        "shoulders",
        "arms",
        "legs",
        "core",
        "cardio",
        "full_body",
    }
    system_count = await db_scalar("SELECT count(*) FROM exercises WHERE gym_id IS NULL")
    assert system_count >= 40

    async with app_conn.begin():
        await _as_gym(app_conn, alpha.gym_id)
        visible = await app_conn.scalar(text("SELECT count(*) FROM exercises"))
        assert visible == system_count
        # Updating or deleting a system exercise silently affects no rows (RLS hides them
        # from UPDATE/DELETE), and inserting one is rejected.
        updated = await app_conn.execute(
            text("UPDATE exercises SET name = 'Hacked' WHERE gym_id IS NULL")
        )
        assert updated.rowcount == 0
        deleted = await app_conn.execute(text("DELETE FROM exercises"))
        assert deleted.rowcount == 0
    with pytest.raises(DBAPIError, match="row-level security"):
        async with app_conn.begin():
            await _as_gym(app_conn, alpha.gym_id)
            await app_conn.execute(
                text(
                    "INSERT INTO exercises (id, gym_id, name, name_key, category, "
                    "exercise_type, difficulty) VALUES (gen_random_uuid(), NULL, 'X', 'x', "
                    "'chest', 'strength', 'beginner')"
                )
            )

    # A gym's own exercise is visible to that gym only, and cannot be planted in another gym.
    async with app_conn.begin():
        await _as_gym(app_conn, alpha.gym_id)
        await app_conn.execute(
            text(
                "INSERT INTO exercises (id, gym_id, name, name_key, category, exercise_type, "
                "difficulty) VALUES (gen_random_uuid(), :gym, 'Sled Push', 'sled push', "
                "'legs', 'strength', 'intermediate')"
            ),
            {"gym": alpha.gym_id},
        )
    async with app_conn.begin():
        await _as_gym(app_conn, bravo.gym_id)
        names = set((await app_conn.execute(text("SELECT name FROM exercises"))).scalars())
        assert "Sled Push" not in names
        changed = await app_conn.execute(
            text("UPDATE exercises SET is_active = false WHERE name = 'Sled Push'")
        )
        assert changed.rowcount == 0
    with pytest.raises(DBAPIError, match="row-level security"):
        async with app_conn.begin():
            await _as_gym(app_conn, bravo.gym_id)
            await app_conn.execute(
                text(
                    "INSERT INTO exercises (id, gym_id, name, name_key, category, "
                    "exercise_type, difficulty) VALUES (gen_random_uuid(), :gym, 'Y', 'y', "
                    "'chest', 'strength', 'beginner')"
                ),
                {"gym": alpha.gym_id},
            )


async def test_training_rows_are_isolated_per_gym(
    client: AsyncClient, app_conn: AsyncConnection
) -> None:
    alpha = await create_owner(client, "alpha")
    bravo = await create_owner(client, "bravo")
    await _trainer(alpha.gym_id, "t.alpha@example.com")
    async with app_conn.begin():
        await _as_gym(app_conn, bravo.gym_id)
        assert await app_conn.scalar(text("SELECT count(*) FROM trainer_profiles")) == 0
        changed = await app_conn.execute(
            text("UPDATE trainer_profiles SET employment_status = 'inactive'")
        )
        assert changed.rowcount == 0
    async with app_conn.begin():
        await _as_gym(app_conn, alpha.gym_id)
        assert await app_conn.scalar(text("SELECT count(*) FROM trainer_profiles")) == 1
        # No DELETE policy: trainer history cannot be deleted by the runtime role.
        deleted = await app_conn.execute(text("DELETE FROM trainer_profiles"))
        assert deleted.rowcount == 0


async def _owner_member(client: AsyncClient, owner: Member, name: str) -> str:
    phone = f"+977 98{uuid.uuid4().int % 10**8:08d}"
    member = await create_member(client, owner, full_name=name, phone=phone)
    return str(member["id"])


async def _session(gym: str, trainer: str, member: str, start: str, end: str) -> None:
    await db_execute(
        "INSERT INTO training_sessions (id, gym_id, trainer_id, member_id, starts_at, ends_at) "
        "VALUES (gen_random_uuid(), :gym, :trainer, :member, :start, :end)",
        gym=gym,
        trainer=trainer,
        member=member,
        start=datetime.fromisoformat(start),
        end=datetime.fromisoformat(end),
    )


async def test_overlapping_sessions_are_rejected_by_the_database(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    trainer = await _trainer(owner.gym_id, "t1@example.com")
    other_trainer = await _trainer(owner.gym_id, "t2@example.com")
    m1 = await _owner_member(client, owner, "Member One")
    m2 = await _owner_member(client, owner, "Member Two")

    await _session(owner.gym_id, trainer, m1, "2027-01-04 10:00+00", "2027-01-04 11:00+00")
    # Same trainer, overlapping time, different member.
    with pytest.raises(IntegrityError, match="ex_training_sessions_trainer_no_overlap"):
        await _session(owner.gym_id, trainer, m2, "2027-01-04 10:30+00", "2027-01-04 11:30+00")
    # Same member, overlapping time, different trainer.
    with pytest.raises(IntegrityError, match="ex_training_sessions_member_no_overlap"):
        await _session(
            owner.gym_id, other_trainer, m1, "2027-01-04 10:45+00", "2027-01-04 11:15+00"
        )
    # Back-to-back sessions are fine (half-open ranges).
    await _session(owner.gym_id, trainer, m2, "2027-01-04 11:00+00", "2027-01-04 12:00+00")
    # A cancelled session frees its slot.
    await db_execute(
        "UPDATE training_sessions SET status = 'cancelled', cancel_reason = 'ill' "
        "WHERE trainer_id = :t AND starts_at = '2027-01-04 10:00+00'",
        t=trainer,
    )
    await _session(owner.gym_id, trainer, m1, "2027-01-04 10:00+00", "2027-01-04 11:00+00")


async def test_notification_constraints_accept_training_kinds(client: AsyncClient) -> None:
    owner = await create_owner(client, "alpha")
    member = await _owner_member(client, owner, "Member One")
    insert = (
        "INSERT INTO notifications (id, gym_id, member_id, kind, channel, dedupe_key, subject, "
        "body, status, audience, created_at) VALUES (gen_random_uuid(), :gym, :member, :kind, "
        "'in_app', :key, 's', 'b', 'sent', :audience, now())"
    )
    await db_execute(
        insert, gym=owner.gym_id, member=member, kind="session_booked", key="a", audience="member"
    )
    with pytest.raises(IntegrityError, match="ck_notifications_audience_valid"):
        await db_execute(
            insert, gym=owner.gym_id, member=member, kind="session_booked", key="b", audience="x"
        )
    with pytest.raises(IntegrityError, match="ck_notifications_member_audience_has_member"):
        await db_execute(
            insert, gym=owner.gym_id, member=None, kind="session_booked", key="c", audience="member"
        )
    with pytest.raises(IntegrityError, match="ck_notifications_kind_valid"):
        await db_execute(
            insert, gym=owner.gym_id, member=member, kind="bogus", key="d", audience="staff"
        )
