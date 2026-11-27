"""Milestone 2 security: role permissions, trainer redaction, cross-tenant denial and RLS
for members, member photos, membership plans and subscriptions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.integration.helpers import (
    API,
    Member,
    add_staff,
    app_role_engine,
    assign,
    bearer,
    create_member,
    create_owner,
    create_plan,
    db_scalar,
    error_code,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@dataclass(frozen=True)
class World:
    owner: Member
    manager: Member
    receptionist: Member
    trainer: Member
    member: dict[str, object]
    plan: dict[str, object]
    subscription: dict[str, object]


@pytest_asyncio.fixture
async def world(client: AsyncClient) -> World:
    owner = await create_owner(client, "sec")
    member = await create_member(
        client,
        owner,
        email="secret@example.com",
        phone="+977 9811111111",
        address="Lazimpat",
        notes="Private medical note",
    )
    plan = await create_plan(client, owner)
    subscription = (await assign(client, owner, str(member["id"]), str(plan["id"]))).json()
    return World(
        owner=owner,
        manager=await add_staff(client, owner, role="manager"),
        receptionist=await add_staff(client, owner, role="receptionist"),
        trainer=await add_staff(client, owner, role="trainer"),
        member=member,
        plan=plan,
        subscription=subscription,
    )


async def _matrix(client: AsyncClient, w: World, actor: Member) -> dict[str, int]:
    g = f"{API}/gyms/{w.owner.gym_id}"
    m, p, s = w.member["id"], w.plan["id"], w.subscription["id"]
    h = bearer(actor.token)
    tag = uuid.uuid4().hex[:6]
    return {
        "list_members": (await client.get(f"{g}/members", headers=h)).status_code,
        "member_stats": (await client.get(f"{g}/members/stats", headers=h)).status_code,
        "view_member": (await client.get(f"{g}/members/{m}", headers=h)).status_code,
        "create_member": (
            await client.post(
                f"{g}/members",
                json={"full_name": "N", "phone": f"98{tag[:4].encode().hex()[:8]}"},
                headers=h,
            )
        ).status_code,
        "update_member": (
            await client.patch(f"{g}/members/{m}", json={"address": "Baneshwor"}, headers=h)
        ).status_code,
        "upload_photo": (
            await client.put(
                f"{g}/members/{m}/photo", files={"file": ("p.png", PNG, "image/png")}, headers=h
            )
        ).status_code,
        "list_plans": (await client.get(f"{g}/plans", headers=h)).status_code,
        "create_plan": (
            await client.post(
                f"{g}/plans",
                json={
                    "name": f"P{tag}",
                    "price": "1",
                    "duration_value": 1,
                    "duration_unit": "days",
                },
                headers=h,
            )
        ).status_code,
        "update_plan": (
            await client.patch(f"{g}/plans/{p}", json={"description": "x"}, headers=h)
        ).status_code,
        "list_subscriptions": (await client.get(f"{g}/subscriptions", headers=h)).status_code,
        "member_history": (
            await client.get(f"{g}/members/{m}/subscriptions", headers=h)
        ).status_code,
        "renew": (
            await client.post(f"{g}/subscriptions/{s}/renew", json={}, headers=h)
        ).status_code,
        "cancel": (
            await client.post(f"{g}/subscriptions/{s}/cancel", json={"reason": "x"}, headers=h)
        ).status_code,
        # Last: deactivating the member would (correctly) block the renewal above.
        "member_status": (
            await client.post(f"{g}/members/{m}/status", json={"status": "inactive"}, headers=h)
        ).status_code,
    }


# 403 = signed in to this gym, but the role lacks the permission.
EXPECTED = {
    "manager": {
        "list_members": 200,
        "member_stats": 200,
        "view_member": 200,
        "create_member": 201,
        "update_member": 200,
        "member_status": 200,
        "upload_photo": 200,
        "list_plans": 200,
        "create_plan": 201,
        "update_plan": 200,
        "list_subscriptions": 200,
        "member_history": 200,
        "renew": 201,
        "cancel": 200,
    },
    "receptionist": {
        "list_members": 200,
        "member_stats": 200,
        "view_member": 200,
        "create_member": 201,
        "update_member": 200,
        "member_status": 403,
        "upload_photo": 200,
        "list_plans": 200,
        "create_plan": 403,
        "update_plan": 403,
        "list_subscriptions": 200,
        "member_history": 200,
        "renew": 201,
        "cancel": 403,
    },
    "trainer": {
        "list_members": 200,
        "member_stats": 200,
        "view_member": 200,
        "create_member": 403,
        "update_member": 403,
        "member_status": 403,
        "upload_photo": 403,
        "list_plans": 200,
        "create_plan": 403,
        "update_plan": 403,
        "list_subscriptions": 403,
        "member_history": 403,
        "renew": 403,
        "cancel": 403,
    },
}


@pytest.mark.parametrize("role", list(EXPECTED))
async def test_role_permission_matrix(client: AsyncClient, world: World, role: str) -> None:
    assert await _matrix(client, world, getattr(world, role)) == EXPECTED[role]


async def test_owner_has_full_access(client: AsyncClient, world: World) -> None:
    results = await _matrix(client, world, world.owner)
    assert all(code in (200, 201) for code in results.values()), results


async def test_unauthenticated_requests_are_rejected(client: AsyncClient, world: World) -> None:
    g = f"{API}/gyms/{world.owner.gym_id}"
    for method, url in (
        ("GET", f"{g}/members"),
        ("POST", f"{g}/members"),
        ("GET", f"{g}/plans"),
        ("GET", f"{g}/subscriptions"),
        ("GET", f"{g}/members/{world.member['id']}/photo"),
    ):
        response = await client.request(method, url, json={})
        assert response.status_code == 401, url


async def test_trainer_sees_only_training_relevant_fields(
    client: AsyncClient, world: World
) -> None:
    g = f"{API}/gyms/{world.owner.gym_id}/members"
    as_trainer = bearer(world.trainer.token)
    detail = (await client.get(f"{g}/{world.member['id']}", headers=as_trainer)).json()
    assert (detail["email"], detail["phone"], detail["address"], detail["notes"]) == (
        None,
        None,
        None,
        None,
    )
    assert detail["contact_visible"] is False
    assert detail["membership"]["status"] == "active"  # standing, but no amounts
    assert detail["full_name"] == world.member["full_name"]
    # Contact details cannot be confirmed by searching for them either.
    for q in ("secret@example.com", "9811111111"):
        page = (await client.get(g, params={"q": q}, headers=as_trainer)).json()
        assert page["total"] == 0, q
        owner_page = (
            await client.get(g, params={"q": q}, headers=bearer(world.owner.token))
        ).json()
        assert owner_page["total"] == 1, q


async def test_private_notes_need_the_notes_permission(client: AsyncClient, world: World) -> None:
    g = f"{API}/gyms/{world.owner.gym_id}/members"
    as_reception = bearer(world.receptionist.token)
    detail = (await client.get(f"{g}/{world.member['id']}", headers=as_reception)).json()
    assert detail["notes"] is None and detail["email"] == "secret@example.com"
    write = await client.patch(
        f"{g}/{world.member['id']}", json={"notes": "x"}, headers=as_reception
    )
    assert (write.status_code, error_code(write)) == (403, "insufficient_permissions")
    create = await client.post(
        g, json={"full_name": "N", "phone": "9800000555", "notes": "x"}, headers=as_reception
    )
    assert create.status_code == 403
    manager_view = (
        await client.get(f"{g}/{world.member['id']}", headers=bearer(world.manager.token))
    ).json()
    assert manager_view["notes"] == "Private medical note"


async def test_gym_b_cannot_touch_gym_a_records(client: AsyncClient, world: World) -> None:
    b = await create_owner(client, "other")
    b_plan = await create_plan(client, b)
    b_member = await create_member(client, b)
    a = f"{API}/gyms/{world.owner.gym_id}"
    m, p, s = world.member["id"], world.plan["id"], world.subscription["id"]
    as_b = bearer(b.token)
    attempts = {
        "list members": await client.get(f"{a}/members", headers=as_b),
        "stats": await client.get(f"{a}/members/stats", headers=as_b),
        "view member": await client.get(f"{a}/members/{m}", headers=as_b),
        "update member": await client.patch(
            f"{a}/members/{m}", json={"full_name": "Hacked"}, headers=as_b
        ),
        "status": await client.post(
            f"{a}/members/{m}/status", json={"status": "suspended"}, headers=as_b
        ),
        "photo": await client.get(f"{a}/members/{m}/photo", headers=as_b),
        "list plans": await client.get(f"{a}/plans", headers=as_b),
        "view plan": await client.get(f"{a}/plans/{p}", headers=as_b),
        "deactivate plan": await client.post(f"{a}/plans/{p}/deactivate", headers=as_b),
        "subscriptions": await client.get(f"{a}/subscriptions", headers=as_b),
        "cancel": await client.post(
            f"{a}/subscriptions/{s}/cancel", json={"reason": "x"}, headers=as_b
        ),
    }
    for name, response in attempts.items():
        assert (response.status_code, error_code(response)) == (404, "gym_not_found"), name

    # Gym A's ids smuggled through gym B's own URLs are simply not found.
    own = f"{API}/gyms/{b.gym_id}"
    smuggled = {
        "member": await client.get(f"{own}/members/{m}", headers=as_b),
        "member update": await client.patch(
            f"{own}/members/{m}", json={"full_name": "Hacked"}, headers=as_b
        ),
        "plan": await client.patch(f"{own}/plans/{p}", json={"price": "1.00"}, headers=as_b),
        "subscription": await client.post(
            f"{own}/subscriptions/{s}/cancel", json={"reason": "x"}, headers=as_b
        ),
        "renew": await client.post(f"{own}/subscriptions/{s}/renew", json={}, headers=as_b),
        "assign A's plan to B's member": await assign(client, b, str(b_member["id"]), str(p)),
        "assign B's plan to A's member": await assign(client, b, str(m), str(b_plan["id"])),
    }
    for name, response in smuggled.items():
        assert response.status_code == 404, f"{name}: {response.text}"

    assert (
        await db_scalar("SELECT full_name FROM members WHERE id = :id", id=m)
        == world.member["full_name"]
    )
    assert (
        await db_scalar("SELECT price::text FROM membership_plans WHERE id = :id", id=p)
        == "1500.00"
    )
    assert (
        await db_scalar("SELECT cancelled_at FROM member_subscriptions WHERE id = :id", id=s)
        is None
    )
    listing = (await client.get(f"{own}/members", headers=as_b)).json()
    assert [x["id"] for x in listing["items"]] == [b_member["id"]]


async def test_rls_isolates_new_tables(client: AsyncClient, world: World) -> None:
    b = await create_owner(client, "rlsb")
    await create_member(client, b)
    await create_plan(client, b)
    a_gym = world.owner.gym_id
    engine = app_role_engine()
    try:
        async with engine.connect() as conn:
            async with conn.begin():  # no tenant context: nothing is visible
                for table in ("members", "membership_plans", "member_subscriptions"):
                    assert await db_scalar(f"SELECT count(DISTINCT gym_id) FROM {table}") >= 1
                    assert await conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table
            async with conn.begin():
                await conn.execute(
                    text("SELECT set_config('app.current_gym_id', :g, true)"), {"g": a_gym}
                )
                for table in ("members", "membership_plans", "member_subscriptions"):
                    gyms = set(
                        (
                            await conn.execute(text(f"SELECT DISTINCT gym_id::text FROM {table}"))
                        ).scalars()
                    )
                    assert gyms == {a_gym}, table
                hijack = await conn.execute(
                    text("UPDATE members SET full_name = 'x' WHERE gym_id = :b"), {"b": b.gym_id}
                )
                assert hijack.rowcount == 0
            with pytest.raises(DBAPIError, match="row-level security"):
                async with conn.begin():
                    await conn.execute(
                        text("SELECT set_config('app.current_gym_id', :g, true)"), {"g": a_gym}
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO membership_plans (id, gym_id, name, price, currency, "
                            "duration_value, duration_unit, created_at, updated_at) "
                            "VALUES (gen_random_uuid(), :b, 'Evil', 1, 'NPR', 1, 'days', "
                            "now(), now())"
                        ),
                        {"b": b.gym_id},
                    )
    finally:
        await engine.dispose()
