"""Subscriptions: assign, expiry, renew, cancel, history, expiry tracking, money."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest_asyncio
from httpx import AsyncClient

from tests.integration.helpers import (
    API,
    Member,
    assign,
    bearer,
    create_member,
    create_owner,
    create_plan,
    db_scalar,
    error_code,
)


@pytest_asyncio.fixture
async def owner(client: AsyncClient) -> Member:
    return await create_owner(client, "subs")


def today() -> date:
    # Test gyms use Asia/Kathmandu (UTC+5:45); compute the gym-local date the same way.
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Kathmandu")).date()


async def test_assign_plan_calculates_expiry_and_amounts(
    client: AsyncClient, owner: Member
) -> None:
    member = await create_member(client, owner)
    plan = await create_plan(client, owner, price="1499.99", grace_period_days=3)
    response = await assign(
        client, owner, member["id"], plan["id"], start_date="2026-01-31", discount_amount="100.10"
    )
    assert response.status_code == 201, response.text
    sub = response.json()
    assert (sub["start_date"], sub["end_date"], sub["grace_end_date"]) == (
        "2026-01-31",
        "2026-02-27",
        "2026-03-02",
    )
    assert (sub["price"], sub["discount_amount"], sub["final_amount"]) == (
        "1499.99",
        "100.10",
        "1399.89",
    )
    assert Decimal(sub["price"]) - Decimal(sub["discount_amount"]) == Decimal(sub["final_amount"])
    assert sub["payment_status"] == "unpaid"  # creating a subscription never marks it paid
    assert sub["member"]["member_code"] == member["member_code"]
    assert sub["plan_name"] == "Monthly"
    stored = await db_scalar("SELECT final_amount::text FROM member_subscriptions")
    assert stored == "1399.89"


async def test_default_start_is_today_and_member_shows_current_membership(
    client: AsyncClient, owner: Member
) -> None:
    member = await create_member(client, owner)
    plan = await create_plan(client, owner, duration_value=30, duration_unit="days")
    sub = (await assign(client, owner, member["id"], plan["id"])).json()
    assert sub["start_date"] == today().isoformat()
    assert sub["end_date"] == (today() + timedelta(days=29)).isoformat()
    assert sub["status"] == "active"
    detail = (
        await client.get(
            f"{API}/gyms/{owner.gym_id}/members/{member['id']}", headers=bearer(owner.token)
        )
    ).json()
    assert detail["membership"] == {
        "status": "active",
        "subscription_id": sub["id"],
        "plan_name": "Monthly",
        "start_date": sub["start_date"],
        "end_date": sub["end_date"],
    }


async def test_invalid_assignments(client: AsyncClient, owner: Member) -> None:
    member = await create_member(client, owner)
    plan = await create_plan(client, owner, price="100.00")
    headers = bearer(owner.token)

    too_much = await assign(client, owner, member["id"], plan["id"], discount_amount="100.01")
    assert (too_much.status_code, error_code(too_much)) == (422, "invalid_discount")
    negative = await assign(client, owner, member["id"], plan["id"], discount_amount="-1")
    assert negative.status_code == 422
    far = await assign(
        client,
        owner,
        member["id"],
        plan["id"],
        start_date=(today() + timedelta(days=400)).isoformat(),
    )
    assert (far.status_code, error_code(far)) == (422, "invalid_start_date")
    missing_plan = await assign(client, owner, member["id"], "00000000-0000-4000-8000-000000000000")
    assert (missing_plan.status_code, error_code(missing_plan)) == (404, "plan_not_found")

    await client.post(f"{API}/gyms/{owner.gym_id}/plans/{plan['id']}/deactivate", headers=headers)
    inactive = await assign(client, owner, member["id"], plan["id"])
    assert (inactive.status_code, error_code(inactive)) == (409, "plan_inactive")
    await client.post(f"{API}/gyms/{owner.gym_id}/plans/{plan['id']}/activate", headers=headers)

    await client.post(
        f"{API}/gyms/{owner.gym_id}/members/{member['id']}/status",
        json={"status": "suspended"},
        headers=headers,
    )
    suspended = await assign(client, owner, member["id"], plan["id"])
    assert (suspended.status_code, error_code(suspended)) == (409, "member_not_active")
    assert await db_scalar("SELECT count(*) FROM member_subscriptions") == 0


async def test_overlapping_subscriptions_are_rejected(client: AsyncClient, owner: Member) -> None:
    member = await create_member(client, owner)
    plan = await create_plan(client, owner)
    first = await assign(client, owner, member["id"], plan["id"], start_date="2026-03-01")
    assert first.status_code == 201
    overlap = await assign(client, owner, member["id"], plan["id"], start_date="2026-03-31")
    assert (overlap.status_code, error_code(overlap)) == (409, "subscription_overlap")
    adjacent = await assign(client, owner, member["id"], plan["id"], start_date="2026-04-01")
    assert adjacent.status_code == 201  # back-to-back periods are fine


async def test_database_rejects_overlap_even_without_the_service_check(
    client: AsyncClient, owner: Member
) -> None:
    member = await create_member(client, owner)
    plan = await create_plan(client, owner)
    sub = (await assign(client, owner, member["id"], plan["id"], start_date="2026-03-01")).json()
    from sqlalchemy.exc import IntegrityError

    from tests.integration.helpers import db_execute

    try:
        await db_execute(
            "INSERT INTO member_subscriptions (id, gym_id, member_id, plan_id, plan_name, "
            "duration_value, duration_unit, start_date, end_date, price, final_amount, currency, "
            "created_at, updated_at) "
            "SELECT gen_random_uuid(), gym_id, member_id, plan_id, plan_name, 1, 'months', "
            "'2026-03-15', '2026-04-14', 1, 1, currency, now(), now() "
            "FROM member_subscriptions WHERE id = :id",
            id=sub["id"],
        )
        raise AssertionError("overlapping row was accepted")
    except IntegrityError as exc:
        assert "ex_member_subscriptions_no_overlap" in str(exc)


async def test_renew_continues_after_current_period(client: AsyncClient, owner: Member) -> None:
    member = await create_member(client, owner)
    plan = await create_plan(client, owner, price="1500.00")
    yearly = await create_plan(
        client, owner, name="Yearly", price="15000.00", duration_value=1, duration_unit="years"
    )
    start = today() - timedelta(days=10)
    current = (
        await assign(client, owner, member["id"], plan["id"], start_date=start.isoformat())
    ).json()
    renew_url = f"{API}/gyms/{owner.gym_id}/subscriptions/{current['id']}/renew"

    renewed = await client.post(renew_url, json={}, headers=bearer(owner.token))
    assert renewed.status_code == 201, renewed.text
    body = renewed.json()
    assert (
        body["start_date"]
        == (date.fromisoformat(current["end_date"]) + timedelta(days=1)).isoformat()
    )
    assert body["renewed_from_id"] == current["id"]
    assert body["status"] == "upcoming"

    twice = await client.post(renew_url, json={}, headers=bearer(owner.token))
    assert (twice.status_code, error_code(twice)) == (409, "subscription_overlap")

    upgrade = await client.post(
        f"{API}/gyms/{owner.gym_id}/subscriptions/{body['id']}/renew",
        json={"plan_id": yearly["id"], "discount_amount": "500.00"},
        headers=bearer(owner.token),
    )
    assert upgrade.status_code == 201
    assert (upgrade.json()["plan_name"], upgrade.json()["final_amount"]) == ("Yearly", "14500.00")

    history = (
        await client.get(
            f"{API}/gyms/{owner.gym_id}/members/{member['id']}/subscriptions",
            headers=bearer(owner.token),
        )
    ).json()
    assert [h["plan_name"] for h in history] == ["Yearly", "Monthly", "Monthly"]  # newest first
    assert (
        await db_scalar("SELECT count(*) FROM audit_logs WHERE action = 'subscription.renewed'")
        == 2
    )


async def test_expired_subscription_renews_from_today(client: AsyncClient, owner: Member) -> None:
    member = await create_member(client, owner)
    plan = await create_plan(client, owner, duration_value=7, duration_unit="days")
    old = (
        await assign(
            client,
            owner,
            member["id"],
            plan["id"],
            start_date=(today() - timedelta(days=30)).isoformat(),
        )
    ).json()
    assert old["status"] == "expired"
    renewed = (
        await client.post(
            f"{API}/gyms/{owner.gym_id}/subscriptions/{old['id']}/renew",
            json={},
            headers=bearer(owner.token),
        )
    ).json()
    assert renewed["start_date"] == today().isoformat()


async def test_cancel_subscription(client: AsyncClient, owner: Member) -> None:
    member = await create_member(client, owner)
    plan = await create_plan(client, owner)
    sub = (await assign(client, owner, member["id"], plan["id"])).json()
    url = f"{API}/gyms/{owner.gym_id}/subscriptions/{sub['id']}/cancel"
    missing_reason = await client.post(url, json={}, headers=bearer(owner.token))
    assert missing_reason.status_code == 422
    cancelled = await client.post(url, json={"reason": "Moved abroad"}, headers=bearer(owner.token))
    assert cancelled.status_code == 200
    assert (cancelled.json()["status"], cancelled.json()["cancellation_reason"]) == (
        "cancelled",
        "Moved abroad",
    )
    again = await client.post(url, json={"reason": "again"}, headers=bearer(owner.token))
    assert (again.status_code, error_code(again)) == (409, "subscription_not_cancellable")
    renew = await client.post(
        f"{API}/gyms/{owner.gym_id}/subscriptions/{sub['id']}/renew",
        json={},
        headers=bearer(owner.token),
    )
    assert (renew.status_code, error_code(renew)) == (409, "subscription_cancelled")
    # A cancelled period no longer blocks a new subscription for the same dates.
    assert (await assign(client, owner, member["id"], plan["id"])).status_code == 201


async def test_expiry_tracking_grace_and_stats(client: AsyncClient, owner: Member) -> None:
    headers = bearer(owner.token)
    plan = await create_plan(
        client, owner, duration_value=10, duration_unit="days", grace_period_days=5
    )
    expired_member = await create_member(client, owner, full_name="Expired E", phone="9800000101")
    grace_member = await create_member(client, owner, full_name="Grace G", phone="9800000102")
    active_member = await create_member(client, owner, full_name="Active A", phone="9800000103")
    await create_member(client, owner, full_name="Never N", phone="9800000104")
    await assign(
        client,
        owner,
        expired_member["id"],
        plan["id"],
        start_date=(today() - timedelta(days=30)).isoformat(),
    )
    grace = (
        await assign(
            client,
            owner,
            grace_member["id"],
            plan["id"],
            start_date=(today() - timedelta(days=12)).isoformat(),
        )
    ).json()
    await assign(
        client,
        owner,
        active_member["id"],
        plan["id"],
        start_date=(today() - timedelta(days=5)).isoformat(),
    )
    assert grace["status"] == "grace"

    subs = f"{API}/gyms/{owner.gym_id}/subscriptions"
    expired = (await client.get(subs, params={"status": "expired"}, headers=headers)).json()
    assert [s["member"]["full_name"] for s in expired["items"]] == ["Expired E"]
    expiring = (await client.get(subs, params={"expiring_within_days": 7}, headers=headers)).json()
    assert [s["member"]["full_name"] for s in expiring["items"]] == ["Active A"]

    members = f"{API}/gyms/{owner.gym_id}/members"
    by = {}
    for kind in ("active", "expired", "none"):
        page = (
            await client.get(
                members, params={"membership": kind, "sort": "full_name"}, headers=headers
            )
        ).json()
        by[kind] = [m["full_name"] for m in page["items"]]
    assert by == {"active": ["Active A", "Grace G"], "expired": ["Expired E"], "none": ["Never N"]}

    stats = (await client.get(f"{members}/stats", headers=headers)).json()
    assert (
        stats["active_memberships"],
        stats["expired_memberships"],
        stats["active_subscriptions"],
    ) == (2, 1, 2)
    assert stats["expiring_soon"] == 1


async def test_plan_edits_do_not_rewrite_existing_subscriptions(
    client: AsyncClient, owner: Member
) -> None:
    member = await create_member(client, owner)
    plan = await create_plan(client, owner, price="1000.00")
    sub = (await assign(client, owner, member["id"], plan["id"], start_date="2026-05-01")).json()
    await client.patch(
        f"{API}/gyms/{owner.gym_id}/plans/{plan['id']}",
        json={"price": "2000.00", "name": "Monthly Plus", "duration_value": 2},
        headers=bearer(owner.token),
    )
    again = (
        await client.get(
            f"{API}/gyms/{owner.gym_id}/subscriptions/{sub['id']}", headers=bearer(owner.token)
        )
    ).json()
    assert (again["price"], again["plan_name"], again["end_date"]) == (
        "1000.00",
        "Monthly",
        "2026-05-31",
    )
