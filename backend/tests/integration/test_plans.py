"""Membership plans: create, validate, update, activate/deactivate, search, quote."""

from __future__ import annotations

from typing import Any

import pytest_asyncio
from httpx import AsyncClient

from tests.integration.helpers import API, Member, bearer, create_owner, create_plan, error_code


@pytest_asyncio.fixture
async def owner(client: AsyncClient) -> Member:
    return await create_owner(client, "plan")


def plans_url(owner: Member, suffix: str = "") -> str:
    return f"{API}/gyms/{owner.gym_id}/plans{suffix}"


async def test_create_plan_defaults_and_money_precision(client: AsyncClient, owner: Member) -> None:
    plan = await create_plan(
        client,
        owner,
        name="Quarterly Gold",
        description="Full access",
        price="4499.99",
        duration_value=3,
        duration_unit="months",
        grace_period_days=5,
        max_visits=60,
        access_restrictions="Off-peak only (6am-4pm)",
        benefits=["Locker", "  Sauna  "],
    )
    assert plan["price"] == "4499.99"  # exact decimal string, never a float
    assert plan["currency"] == "NPR"  # defaults to the gym currency
    assert plan["benefits"] == ["Locker", "Sauna"]
    assert (plan["duration_value"], plan["duration_unit"], plan["grace_period_days"]) == (
        3,
        "months",
        5,
    )
    assert plan["is_active"] is True


async def test_templates_cover_standard_durations(client: AsyncClient, owner: Member) -> None:
    templates = (
        await client.get(plans_url(owner, "/templates"), headers=bearer(owner.token))
    ).json()
    assert [(t["key"], t["duration_value"], t["duration_unit"]) for t in templates] == [
        ("monthly", 1, "months"),
        ("quarterly", 3, "months"),
        ("half_yearly", 6, "months"),
        ("yearly", 1, "years"),
    ]


async def test_invalid_price_and_duration(client: AsyncClient, owner: Member) -> None:
    base = {"name": "P", "price": "100.00", "duration_value": 1, "duration_unit": "months"}
    cases: list[tuple[dict[str, Any], str | None]] = [
        ({"price": "-1.00"}, "price"),
        ({"price": "10.999"}, "price"),  # more than 2 decimal places
        ({"price": "abc"}, "price"),
        ({"price": "NaN"}, "price"),
        ({"price": "12345678901.00"}, "price"),  # exceeds NUMERIC(12,2)
        ({"duration_value": 0}, None),
        ({"duration_value": 121, "duration_unit": "months"}, None),
        ({"duration_value": 11, "duration_unit": "years"}, None),
        ({"duration_unit": "fortnights"}, "duration_unit"),
        ({"grace_period_days": 91}, "grace_period_days"),
        ({"max_visits": 0}, "max_visits"),
        ({"currency": "RUPEES"}, "currency"),
        ({"benefits": ["x"] * 21}, "benefits"),
    ]
    for override, field in cases:
        response = await client.post(
            plans_url(owner), json={**base, **override}, headers=bearer(owner.token)
        )
        assert response.status_code == 422, override
        if field:
            assert field in {d["field"] for d in response.json()["error"]["details"]}, override


async def test_duplicate_name_update_and_activation(client: AsyncClient, owner: Member) -> None:
    plan = await create_plan(client, owner, name="Monthly")
    duplicate = await client.post(
        plans_url(owner),
        json={"name": "Monthly", "price": "1", "duration_value": 1, "duration_unit": "days"},
        headers=bearer(owner.token),
    )
    assert (duplicate.status_code, error_code(duplicate)) == (409, "plan_name_taken")

    url = plans_url(owner, f"/{plan['id']}")
    updated = await client.patch(
        url, json={"price": "1600.50", "benefits": ["Towel"]}, headers=bearer(owner.token)
    )
    assert updated.status_code == 200
    assert (updated.json()["price"], updated.json()["benefits"]) == ("1600.50", ["Towel"])
    too_long = await client.patch(
        url, json={"duration_unit": "years", "duration_value": 50}, headers=bearer(owner.token)
    )
    assert too_long.status_code == 422
    unit_only = await client.patch(
        url, json={"duration_value": 400}, headers=bearer(owner.token)
    )  # 400 months
    assert (unit_only.status_code, error_code(unit_only)) == (422, "invalid_duration")

    off = await client.post(f"{url}/deactivate", headers=bearer(owner.token))
    assert off.json()["is_active"] is False
    again = await client.post(f"{url}/deactivate", headers=bearer(owner.token))
    assert (again.status_code, error_code(again)) == (409, "plan_status_unchanged")
    assert (await client.post(f"{url}/activate", headers=bearer(owner.token))).json()[
        "is_active"
    ] is True


async def test_search_and_filter_plans(client: AsyncClient, owner: Member) -> None:
    await create_plan(client, owner, name="Monthly", price="1500.00")
    yearly = await create_plan(
        client,
        owner,
        name="Yearly Saver",
        price="15000.00",
        duration_value=1,
        duration_unit="years",
    )
    await create_plan(
        client, owner, name="Day Pass", price="300.00", duration_value=1, duration_unit="days"
    )
    await client.post(plans_url(owner, f"/{yearly['id']}/deactivate"), headers=bearer(owner.token))
    headers = bearer(owner.token)

    async def names(**params: Any) -> list[str]:
        return [
            p["name"]
            for p in (await client.get(plans_url(owner), params=params, headers=headers)).json()[
                "items"
            ]
        ]

    assert await names() == ["Day Pass", "Monthly", "Yearly Saver"]
    assert await names(q="saver") == ["Yearly Saver"]
    assert await names(is_active="true") == ["Day Pass", "Monthly"]
    assert await names(duration_unit="days") == ["Day Pass"]
    assert await names(sort="-price") == ["Yearly Saver", "Monthly", "Day Pass"]


async def test_quote_previews_expiry_and_amount(client: AsyncClient, owner: Member) -> None:
    plan = await create_plan(client, owner, price="1000.10", grace_period_days=3)
    quote = await client.get(
        plans_url(owner, f"/{plan['id']}/quote"),
        params={"start_date": "2026-01-31", "discount_amount": "0.20"},
        headers=bearer(owner.token),
    )
    assert quote.status_code == 200, quote.text
    assert quote.json() | {"plan_id": None} == {
        "plan_id": None,
        "start_date": "2026-01-31",
        "end_date": "2026-02-27",
        "grace_end_date": "2026-03-02",
        "price": "1000.10",
        "discount_amount": "0.20",
        "final_amount": "999.90",
        "currency": "NPR",
    }
    too_much = await client.get(
        plans_url(owner, f"/{plan['id']}/quote"),
        params={"discount_amount": "1000.11"},
        headers=bearer(owner.token),
    )
    assert (too_much.status_code, error_code(too_much)) == (422, "invalid_discount")
