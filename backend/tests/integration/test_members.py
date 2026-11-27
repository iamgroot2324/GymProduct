"""Member registration, validation, updates, search/filter/pagination, status and photos."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest_asyncio
from httpx import AsyncClient

from tests.integration.helpers import (
    API,
    Member,
    bearer,
    create_member,
    create_owner,
    db_execute,
    db_scalar,
    error_code,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def gym_today() -> date:
    """The test gyms use Asia/Kathmandu; "today" is evaluated in the gym's time zone."""
    return datetime.now(ZoneInfo("Asia/Kathmandu")).date()


@pytest_asyncio.fixture
async def owner(client: AsyncClient) -> Member:
    return await create_owner(client, "mem")


def members_url(owner: Member, suffix: str = "") -> str:
    return f"{API}/gyms/{owner.gym_id}/members{suffix}"


async def test_register_member_generates_sequential_codes(
    client: AsyncClient, owner: Member
) -> None:
    first = await create_member(
        client,
        owner,
        full_name="  Asha   Gurung ",
        email="Asha@Example.com",
        phone="+977 9841-000001",
        date_of_birth="1995-04-12",
        gender="female",
        address="Thamel, Kathmandu",
        emergency_contact_name="Ram Gurung",
        emergency_contact_phone="+977 9841000002",
        notes="Knee injury in 2024; avoid deep squats.",
    )
    second = await create_member(client, owner, full_name="Bikash Rai", phone="9800000000")
    assert (first["member_code"], second["member_code"]) == ("M00001", "M00002")
    assert first["full_name"] == "Asha Gurung"
    assert first["email"] == "asha@example.com"
    assert first["status"] == "active"
    assert first["joined_on"] == gym_today().isoformat()  # "today" in the gym's time zone
    assert first["membership"] == {
        "status": "none",
        "subscription_id": None,
        "plan_name": None,
        "start_date": None,
        "end_date": None,
    }
    assert first["notes"] == "Knee injury in 2024; avoid deep squats."
    assert first["contact_visible"] is True
    assert await db_scalar("SELECT count(*) FROM audit_logs WHERE action = 'member.created'") == 2


async def test_custom_and_duplicate_member_codes(client: AsyncClient, owner: Member) -> None:
    custom = await create_member(client, owner, member_code="card-0042", phone="9800000001")
    assert custom["member_code"] == "CARD-0042"
    duplicate = await client.post(
        members_url(owner),
        json={"full_name": "Other", "phone": "9800000002", "member_code": "CARD-0042"},
        headers=bearer(owner.token),
    )
    assert duplicate.status_code == 409
    assert error_code(duplicate) == "member_code_taken"
    # Generated codes skip numbers already claimed by custom codes.
    await create_member(client, owner, member_code="M00001", phone="9800000003")
    generated = await create_member(client, owner, phone="9800000004")
    assert generated["member_code"] == "M00002"


async def test_duplicate_email_within_gym_is_rejected(client: AsyncClient, owner: Member) -> None:
    await create_member(client, owner, email="dup@example.com")
    response = await client.post(
        members_url(owner),
        json={"full_name": "Twin", "email": "DUP@example.com"},
        headers=bearer(owner.token),
    )
    assert response.status_code == 409
    assert error_code(response) == "member_email_taken"


async def test_invalid_member_input(client: AsyncClient, owner: Member) -> None:
    future = (gym_today() + timedelta(days=5)).isoformat()
    cases = [
        ({"phone": "9800000000"}, {"full_name"}),
        ({"full_name": "X", "email": "not-an-email"}, {"email"}),
        ({"full_name": "X", "phone": "call me"}, {"phone"}),
        ({"full_name": "X", "phone": "9800000000", "date_of_birth": future}, {"date_of_birth"}),
        ({"full_name": "X", "phone": "9800000000", "gender": "robot"}, {"gender"}),
        ({"full_name": "X", "phone": "9800000000", "member_code": "bad code!"}, {"member_code"}),
        ({"full_name": "X", "phone": "9800000000", "status": "active"}, {"status"}),
    ]
    for payload, fields in cases:
        response = await client.post(members_url(owner), json=payload, headers=bearer(owner.token))
        assert response.status_code == 422, payload
        assert {d["field"] for d in response.json()["error"]["details"]} == fields, payload

    no_contact = await client.post(
        members_url(owner), json={"full_name": "X"}, headers=bearer(owner.token)
    )
    assert no_contact.status_code == 422
    assert "email address or a phone number" in no_contact.text

    future_join = await client.post(
        members_url(owner),
        json={"full_name": "X", "phone": "9800000000", "joined_on": future},
        headers=bearer(owner.token),
    )
    assert future_join.status_code == 422
    assert error_code(future_join) == "invalid_joining_date"


async def test_update_member(client: AsyncClient, owner: Member) -> None:
    member = await create_member(client, owner, email="old@example.com")
    url = members_url(owner, f"/{member['id']}")
    response = await client.patch(
        url,
        json={"full_name": "Asha G.", "email": "new@example.com", "address": "Pokhara"},
        headers=bearer(owner.token),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["full_name"], body["email"], body["address"]) == (
        "Asha G.",
        "new@example.com",
        "Pokhara",
    )
    assert body["member_code"] == member["member_code"]

    # Removing the last contact method is refused.
    cleared = await client.patch(
        url, json={"email": None, "phone": None}, headers=bearer(owner.token)
    )
    assert cleared.status_code == 422
    assert error_code(cleared) == "member_contact_required"

    for payload in ({}, {"full_name": None}, {"member_code": "NEW"}):
        bad = await client.patch(url, json=payload, headers=bearer(owner.token))
        assert bad.status_code == 422, payload

    fields = await db_scalar(
        "SELECT details->'fields' FROM audit_logs WHERE action = 'member.updated'"
    )
    assert fields == ["address", "email", "full_name"]  # names only, never values


async def test_search_filter_sort_and_paginate(client: AsyncClient, owner: Member) -> None:
    await create_member(
        client, owner, full_name="Asha Gurung", email="asha@example.com", phone="+977 9841-111111"
    )
    await create_member(client, owner, full_name="Bikash Rai", phone="9800222222")
    await create_member(client, owner, full_name="Chandra Thapa", email="chandra@example.com")
    await create_member(client, owner, full_name="Dipa 100% Shrestha", phone="9800333333")
    await db_execute("UPDATE members SET joined_on = '2026-01-10' WHERE full_name = 'Bikash Rai'")
    headers = bearer(owner.token)

    async def names(**params: Any) -> list[str]:
        response = await client.get(members_url(owner), params=params, headers=headers)
        assert response.status_code == 200, response.text
        return [m["full_name"] for m in response.json()["items"]]

    assert await names(q="asha") == ["Asha Gurung"]
    assert await names(q="chandra@example") == ["Chandra Thapa"]
    assert await names(q="9841111111") == ["Asha Gurung"]  # digits match formatted phones
    assert await names(q="M00002") == ["Bikash Rai"]
    assert await names(q="100%") == ["Dipa 100% Shrestha"]  # LIKE wildcards are escaped
    assert await names(q="%") == ["Dipa 100% Shrestha"]
    assert await names(joined_to="2026-01-31") == ["Bikash Rai"]
    assert await names(sort="full_name") == [
        "Asha Gurung",
        "Bikash Rai",
        "Chandra Thapa",
        "Dipa 100% Shrestha",
    ]
    assert await names(sort="-full_name", limit=2) == ["Dipa 100% Shrestha", "Chandra Thapa"]
    page = (
        await client.get(
            members_url(owner),
            params={"sort": "full_name", "limit": 2, "offset": 2},
            headers=headers,
        )
    ).json()
    assert ([m["full_name"] for m in page["items"]], page["total"]) == (
        ["Chandra Thapa", "Dipa 100% Shrestha"],
        4,
    )

    bad = await client.get(members_url(owner), params={"sort": "password"}, headers=headers)
    assert bad.status_code == 422


async def test_suspend_deactivate_and_reactivate(client: AsyncClient, owner: Member) -> None:
    member = await create_member(client, owner)
    url = members_url(owner, f"/{member['id']}/status")
    headers = bearer(owner.token)
    suspended = await client.post(
        url, json={"status": "suspended", "reason": "Unpaid dues"}, headers=headers
    )
    assert suspended.status_code == 200
    assert (suspended.json()["status"], suspended.json()["status_reason"]) == (
        "suspended",
        "Unpaid dues",
    )
    again = await client.post(url, json={"status": "suspended"}, headers=headers)
    assert (again.status_code, error_code(again)) == (409, "member_status_unchanged")
    assert (await client.post(url, json={"status": "inactive"}, headers=headers)).json()[
        "status"
    ] == "inactive"
    assert (await client.post(url, json={"status": "active"}, headers=headers)).json()[
        "status"
    ] == "active"

    listed = await client.get(members_url(owner), params={"status": "active"}, headers=headers)
    assert listed.json()["total"] == 1
    bad = await client.post(url, json={"status": "deleted"}, headers=headers)
    assert bad.status_code == 422


async def test_photo_upload_download_and_validation(client: AsyncClient, owner: Member) -> None:
    member = await create_member(client, owner)
    url = members_url(owner, f"/{member['id']}/photo")
    headers = bearer(owner.token)

    uploaded = await client.put(url, files={"file": ("me.png", PNG, "image/png")}, headers=headers)
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["has_photo"] is True
    download = await client.get(url, headers=headers)
    assert download.status_code == 200
    assert download.headers["content-type"] == "image/png"
    assert download.content == PNG

    # The declared type is ignored: content is sniffed.
    fake = await client.put(
        url, files={"file": ("x.png", b"<script>alert(1)</script>", "image/png")}, headers=headers
    )
    assert (fake.status_code, error_code(fake)) == (422, "invalid_photo")
    too_big = await client.put(
        url,
        files={"file": ("big.png", PNG + b"\x00" * (2 * 1024 * 1024), "image/png")},
        headers=headers,
    )
    assert (too_big.status_code, error_code(too_big)) == (422, "invalid_photo")

    assert (await client.delete(url, headers=headers)).status_code == 204
    assert (await client.get(url, headers=headers)).status_code == 404


async def test_stats_reflect_real_data(client: AsyncClient, owner: Member) -> None:
    a = await create_member(client, owner)
    b = await create_member(client, owner, phone="9800000009")
    await create_member(client, owner, phone="9800000010")
    headers = bearer(owner.token)
    await client.post(
        members_url(owner, f"/{a['id']}/status"), json={"status": "suspended"}, headers=headers
    )
    await client.post(
        members_url(owner, f"/{b['id']}/status"), json={"status": "inactive"}, headers=headers
    )
    stats = (await client.get(members_url(owner, "/stats"), headers=headers)).json()
    assert stats == {
        "total": 3,
        "active": 1,
        "inactive": 1,
        "suspended": 1,
        "new_this_month": 3,
        "active_memberships": 0,
        "expired_memberships": 0,
        "expiring_soon": 0,
        "active_subscriptions": 0,
    }


async def test_unknown_member_is_404(client: AsyncClient, owner: Member) -> None:
    response = await client.get(
        members_url(owner, "/00000000-0000-4000-8000-000000000000"), headers=bearer(owner.token)
    )
    assert (response.status_code, error_code(response)) == (404, "member_not_found")
