"""Financial reports, reminders/notifications, RBAC, tenant isolation and RLS for Milestone 3."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text

from app.jobs import run_reminders
from app.services.email import OutgoingEmail
from tests.integration.conftest import ApiFactory
from tests.integration.helpers import (
    API,
    Member,
    RecordingEmailSender,
    add_staff,
    app_role_engine,
    assign,
    bearer,
    create_member,
    create_owner,
    create_plan,
    db_execute,
    db_scalar,
    enable_methods,
    pay,
    sell,
)


def gym_date() -> date:
    return datetime.now(ZoneInfo("Asia/Kathmandu")).date()  # the test gyms' time zone


def url(actor: Member, path: str) -> str:
    return f"{API}/gyms/{actor.gym_id}{path}"


# --- Reports ----------------------------------------------------------------------------------


async def test_summary_counts_only_completed_money_net_of_refunds(client: AsyncClient) -> None:
    owner = await create_owner(client, "fin")
    await enable_methods(client, owner, ["cash", "bank_transfer"])
    a = await sell(client, owner, price="1000.00")
    b = await sell(client, owner, price="2000.00", phone="9800000101")
    c = await sell(client, owner, price="500.00", phone="9800000102")

    cash = (await pay(client, owner, a["invoice"]["id"], "1000.00")).json()
    await pay(client, owner, b["invoice"]["id"], "800.00")
    pending = await pay(
        client, owner, c["invoice"]["id"], "500.00", method="bank_transfer", reference="TRX 1"
    )
    assert pending.json()["status"] == "pending"
    refund = await client.post(
        url(owner, f"/payments/{cash['id']}/refunds"),
        json={"amount": "250.00", "reason": "Pro-rata"},
        headers=bearer(owner.token),
    )
    assert refund.status_code == 201, refund.text

    s = (await client.get(url(owner, "/finance/summary"), headers=bearer(owner.token))).json()
    assert (s["collected_gross"], s["refunded"], s["collected_net"]) == (
        "1800.00",
        "250.00",
        "1550.00",
    )
    assert s["successful_transactions"] == 2
    assert s["net_today"] == s["net_this_week"] == s["net_this_month"] == "1550.00"
    # Pending bank transfers are reported separately and never counted as revenue.
    assert (s["pending_bank_transfers"], s["pending_bank_transfer_amount"]) == (1, "500.00")
    assert s["invoiced"] == "3500.00"
    # outstanding = 3500 billed - 1550 net paid (the refunded 250 is owed again)
    assert s["outstanding"] == "1950.00"
    methods = {m["method"]: m for m in s["methods"]}
    assert set(methods) == {"cash"}
    assert (methods["cash"]["count"], methods["cash"]["gross"], methods["cash"]["net"]) == (
        2,
        "1800.00",
        "1550.00",
    )
    top = s["top_plans"]
    assert top[0]["net"] == "800.00" and top[1]["net"] == "750.00"

    series = (await client.get(url(owner, "/finance/revenue"), headers=bearer(owner.token))).json()
    assert len(series) == 30
    today = [p for p in series if p["transactions"]]
    assert len(today) == 1 and (today[0]["collected"], today[0]["refunded"], today[0]["net"]) == (
        "1800.00",
        "250.00",
        "1550.00",
    )
    monthly = (
        await client.get(
            url(owner, "/finance/revenue"),
            params={"granularity": "month"},
            headers=bearer(owner.token),
        )
    ).json()
    assert sum(1 for p in monthly if p["transactions"]) == 1

    # A future window shows nothing collected.
    future = gym_date() + timedelta(days=400)
    empty = (
        await client.get(
            url(owner, "/finance/summary"),
            params={"date_from": str(future), "date_to": str(future)},
            headers=bearer(owner.token),
        )
    ).json()
    assert empty["collected_net"] == "0.00"
    bad = await client.get(
        url(owner, "/finance/summary"),
        params={"date_from": "2026-12-31", "date_to": "2026-01-01"},
        headers=bearer(owner.token),
    )
    assert bad.status_code == 422


async def test_csv_export_is_injection_safe(client: AsyncClient) -> None:
    owner = await create_owner(client, "csv")
    await enable_methods(client, owner, ["cash"])
    sale = await sell(client, owner, price="100.00", full_name='=HYPERLINK("http://x")')
    await pay(client, owner, sale["invoice"]["id"], "100.00", notes="@SUM(A1)")
    response = await client.get(url(owner, "/finance/export.csv"), headers=bearer(owner.token))
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(response.text.lstrip("﻿"))))
    assert len(rows) == 2
    cells = [cell for row in rows[1:] for cell in row]
    assert all(not cell.startswith(("=", "+", "-", "@")) for cell in cells if cell), cells
    assert any(cell.startswith("'=HYPERLINK") for cell in cells)


# --- Reminders & notifications ---------------------------------------------------------------


async def reminder_world(
    make_api: ApiFactory,
) -> tuple[FastAPI, AsyncClient, Member, RecordingEmailSender]:
    app, client = await make_api()
    sender = RecordingEmailSender()
    app.state.email_sender = sender  # never real SMTP in tests
    owner = await create_owner(client, "rem")
    await enable_methods(
        client,
        owner,
        ["cash"],
        email_reminders_enabled=True,
        expiry_reminder_days=7,
        due_reminder_days=3,
        invoice_due_days=0,
    )
    today = gym_date()
    plan = await create_plan(
        client, owner, name="Week", duration_value=1, duration_unit="weeks", price="300.00"
    )
    # Expiring soon (ends within 7 days) + invoice due today, consented member with email.
    expiring = await create_member(client, owner, full_name="Expiring Ema", email="ema@example.com")
    r = await assign(
        client, owner, expiring["id"], plan["id"], start_date=str(today - timedelta(days=2))
    )
    assert r.status_code == 201, r.text
    # Expired a couple of days ago; no consent -> in-app only.
    expired = await create_member(
        client, owner, full_name="Expired Eli", email="eli@example.com", phone="9800000201"
    )
    r = await assign(
        client, owner, expired["id"], plan["id"], start_date=str(today - timedelta(days=10))
    )
    assert r.status_code == 201, r.text
    consent = await client.put(
        url(owner, f"/members/{expiring['id']}/notification-preferences"),
        json={"email_reminders": True},
        headers=bearer(owner.token),
    )
    assert consent.status_code == 200 and consent.json()["consent_recorded_at"]
    return app, client, owner, sender


async def test_reminders_dedupe_consent_and_history(make_api: ApiFactory) -> None:
    _, client, owner, sender = await reminder_world(make_api)
    first = await client.post(url(owner, "/reminders/run"), headers=bearer(owner.token))
    assert first.status_code == 200, first.text
    result = first.json()
    assert result["created"] >= 3 and result["emails_queued"] >= 1
    kinds = {
        (n["kind"], n["channel"])
        for n in (
            await client.get(
                url(owner, "/notifications"), params={"limit": 100}, headers=bearer(owner.token)
            )
        ).json()["items"]
    }
    assert ("membership_expiring", "in_app") in kinds
    assert ("membership_expired", "in_app") in kinds
    assert ("membership_expired", "email") not in kinds  # no consent recorded for that member
    assert ("membership_expiring", "email") in kinds
    assert ("invoice_due_soon", "in_app") in kinds
    assert {m.to for m in sender.sent} == {"ema@example.com"}
    assert all(isinstance(m, OutgoingEmail) for m in sender.sent)

    second = (await client.post(url(owner, "/reminders/run"), headers=bearer(owner.token))).json()
    assert (second["created"], second["emails_queued"]) == (0, 0)  # deduplicated
    assert len({m.subject for m in sender.sent}) == len(sender.sent)

    unread = (
        await client.get(
            url(owner, "/notifications"),
            params={"unread": True, "channel": "in_app"},
            headers=bearer(owner.token),
        )
    ).json()
    note_id = unread["items"][0]["id"]
    marked = await client.post(
        url(owner, f"/notifications/{note_id}/read"), headers=bearer(owner.token)
    )
    assert marked.json()["read_at"] is not None
    again = (
        await client.get(
            url(owner, "/notifications"),
            params={"unread": True, "channel": "in_app"},
            headers=bearer(owner.token),
        )
    ).json()
    assert again["total"] == unread["total"] - 1
    assert await db_scalar("SELECT count(*) FROM audit_logs WHERE action = 'reminders.run'") == 2


class FailingSender:
    def __init__(self) -> None:
        self.calls = 0

    def send(self, message: OutgoingEmail) -> None:
        self.calls += 1
        raise ConnectionError("smtp down")


async def test_failed_emails_retry_then_stop(make_api: ApiFactory) -> None:
    app, client, owner, _ = await reminder_world(make_api)
    failing = FailingSender()
    app.state.email_sender = failing
    for _ in range(5):
        assert (
            await client.post(url(owner, "/reminders/run"), headers=bearer(owner.token))
        ).status_code == 200
    emails = await db_scalar("SELECT count(*) FROM notifications WHERE channel = 'email'")
    assert emails >= 1
    assert failing.calls == emails * 3  # MAX_ATTEMPTS, then given up
    assert await db_scalar("SELECT max(attempts) FROM notifications WHERE channel = 'email'") == 3
    assert (
        await db_scalar(
            "SELECT count(*) FROM notifications WHERE channel = 'email' AND status <> 'failed'"
        )
        == 0
    )
    assert await db_scalar(
        "SELECT bool_and(last_error IS NOT NULL) FROM notifications WHERE channel = 'email'"
    )


async def test_scheduler_job_runs_every_gym_and_honours_disable(make_api: ApiFactory) -> None:
    app, client, owner, sender = await reminder_world(make_api)
    other = await create_owner(client, "rem2")
    await enable_methods(client, other, ["cash"], reminders_enabled=False)
    await sell(client, other, price="100.00", phone="9800000301")
    result = await run_reminders(app.state.settings, engine=app.state.engine, sender=sender)
    assert result[owner.gym_id]["created"] >= 3
    assert result[other.gym_id] == {"created": 0, "emails_queued": 0, "disabled": 1}
    rows = await db_scalar("SELECT count(*) FROM notifications WHERE gym_id = :g", g=other.gym_id)
    assert rows == 0


# --- RBAC & tenant isolation ------------------------------------------------------------------


async def test_finance_rbac_matrix(client: AsyncClient) -> None:
    owner = await create_owner(client, "rbac")
    await enable_methods(client, owner, ["cash", "bank_transfer"])
    manager = await add_staff(client, owner, role="manager")
    reception = await add_staff(client, owner, role="receptionist")
    trainer = await add_staff(client, owner, role="trainer")
    sale = await sell(client, owner, price="1000.00")
    inv = sale["invoice"]["id"]
    transfer = (
        await pay(client, reception, inv, "100.00", method="bank_transfer", reference="R-1")
    ).json()
    cash = (await pay(client, reception, inv, "100.00")).json()

    async def status(actor: Member, method: str, path: str, **kw: Any) -> int:
        return (
            await client.request(method, url(actor, path), headers=bearer(actor.token), **kw)
        ).status_code

    checks: list[tuple[str, str, dict[str, Any], dict[str, int]]] = [
        ("GET", "/invoices", {}, {"manager": 200, "receptionist": 200, "trainer": 403}),
        ("GET", "/payments", {}, {"manager": 200, "receptionist": 200, "trainer": 403}),
        ("GET", "/finance/summary", {}, {"manager": 200, "receptionist": 403, "trainer": 403}),
        ("GET", "/finance/export.csv", {}, {"manager": 200, "receptionist": 403, "trainer": 403}),
        (
            "PATCH",
            "/finance/settings",
            {"json": {"tax_rate": "13"}},
            {"manager": 200, "receptionist": 403, "trainer": 403},
        ),
        ("POST", "/reminders/run", {}, {"manager": 200, "receptionist": 403, "trainer": 403}),
        ("GET", "/notifications", {}, {"manager": 200, "receptionist": 200, "trainer": 403}),
        (
            "POST",
            f"/invoices/{inv}/payments",
            {"json": {"method": "cash", "amount": "1.00"}},
            {"receptionist": 201, "trainer": 403},
        ),
        (
            "POST",
            f"/payments/{cash['id']}/refunds",
            {"json": {"amount": "1.00", "reason": "x"}},
            {"receptionist": 403, "trainer": 403, "manager": 201},
        ),
        (
            "POST",
            f"/payments/{transfer['id']}/reject",
            {"json": {"reason": "no"}},
            {"receptionist": 403, "trainer": 403},
        ),
        (
            "POST",
            f"/payments/{transfer['id']}/approve",
            {},
            {"receptionist": 403, "trainer": 403, "manager": 200},
        ),
        (
            "POST",
            f"/invoices/{inv}/cancel",
            {"json": {"reason": "x"}},
            {"receptionist": 403, "trainer": 403},
        ),
    ]
    actors = {"manager": manager, "receptionist": reception, "trainer": trainer}
    failures = []
    for method, path, kw, expected in checks:
        for role, code in expected.items():
            got = await status(actors[role], method, path, **kw)
            if got != code:
                failures.append((role, method, path, got, code))
    assert not failures, failures


async def test_cross_tenant_finance_access_is_not_found(client: AsyncClient) -> None:
    a = await create_owner(client, "ta")
    b = await create_owner(client, "tb")
    await enable_methods(client, a, ["cash"])
    sale = await sell(client, a, price="500.00")
    payment = (await pay(client, a, sale["invoice"]["id"], "500.00")).json()
    inv = sale["invoice"]["id"]
    for path in (
        f"/invoices/{inv}",
        f"/invoices/{inv}/pdf",
        f"/payments/{payment['id']}",
        f"/payments/{payment['id']}/receipt.pdf",
    ):
        r = await client.get(f"{API}/gyms/{b.gym_id}{path}", headers=bearer(b.token))
        assert r.status_code == 404, path
    # B using A's gym id in the URL is refused outright.
    assert (await client.get(url(a, "/invoices"), headers=bearer(b.token))).status_code == 404
    r = await client.post(
        f"{API}/gyms/{b.gym_id}/payments/{payment['id']}/refunds",
        json={"amount": "1.00", "reason": "steal"},
        headers=bearer(b.token),
    )
    assert r.status_code == 404
    r = await pay(client, b, inv, "1.00")
    assert r.status_code == 404
    assert (await client.get(f"{API}/gyms/{b.gym_id}/payments", headers=bearer(b.token))).json()[
        "total"
    ] == 0


async def test_rls_on_financial_tables(client: AsyncClient) -> None:
    a = await create_owner(client, "ra")
    b = await create_owner(client, "rb")
    for owner in (a, b):
        await enable_methods(client, owner, ["cash"])
        sale = await sell(client, owner, price="500.00")
        assert (await pay(client, owner, sale["invoice"]["id"], "500.00")).status_code == 201
    tables = ("invoices", "invoice_items", "payments", "gym_billing_settings", "notifications")
    engine = app_role_engine()
    try:
        async with engine.connect() as conn:
            async with conn.begin():
                for table in tables:
                    assert await conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table
            async with conn.begin():
                await conn.execute(
                    text("SELECT set_config('app.current_gym_id', :g, true)"), {"g": a.gym_id}
                )
                for table in ("invoices", "payments", "gym_billing_settings"):
                    gyms = set(
                        (
                            await conn.execute(text(f"SELECT DISTINCT gym_id::text FROM {table}"))
                        ).scalars()
                    )
                    assert gyms == {a.gym_id}, table
                # Financial history cannot be deleted by the application role, even in its own gym.
                for table in ("payments", "invoices", "invoice_items"):
                    deleted = await conn.execute(text(f"DELETE FROM {table}"))
                    assert deleted.rowcount == 0, table
                tamper = await conn.execute(
                    text("UPDATE payments SET amount = 1 WHERE gym_id = :b"), {"b": b.gym_id}
                )
                assert tamper.rowcount == 0
            async with conn.begin():
                # The gateway-reference GUC reveals exactly the matching payment and nothing else.
                ref = await db_scalar("SELECT id::text FROM payments WHERE gym_id = :g", g=b.gym_id)
                await db_execute("UPDATE payments SET provider_reference = :r WHERE id = :r", r=ref)
                await conn.execute(
                    text("SELECT set_config('app.gateway_reference', :r, true)"), {"r": ref}
                )
                assert await conn.scalar(text("SELECT count(*) FROM payments")) == 1
                assert await conn.scalar(text("SELECT count(*) FROM invoices")) == 0
    finally:
        await engine.dispose()
    assert await db_scalar("SELECT count(*) FROM payments") == 2


@pytest.mark.parametrize("amount", ["0", "-5", "1.005", "abc", "100000000000"])
async def test_invalid_amounts_rejected(client: AsyncClient, amount: str) -> None:
    owner = await create_owner(client, "amt")
    await enable_methods(client, owner, ["cash"])
    sale = await sell(client, owner, price="500.00")
    r = await pay(client, owner, sale["invoice"]["id"], amount)
    assert r.status_code == 422, (amount, r.text)
    assert await db_scalar("SELECT count(*) FROM payments") == 0
