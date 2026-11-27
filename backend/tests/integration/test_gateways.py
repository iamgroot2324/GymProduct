"""Online payment security: forged callbacks, signatures, duplicates, provider verification.

Providers are simulated with httpx.MockTransport (never the real network); responses follow
the documented eSewa status API and Khalti initiate/lookup formats.
"""

from __future__ import annotations

import base64
import json
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest_asyncio
from fastapi import FastAPI
from httpx import AsyncClient

from app.services.gateways.esewa import sign, signature_message
from tests.integration.conftest import ApiFactory
from tests.integration.helpers import (
    API,
    Member,
    bearer,
    create_owner,
    db_execute,
    db_scalar,
    enable_methods,
    error_code,
    sell,
)

SECRET = "8gBm/:&EnhH.1/q"  # eSewa's published UAT secret (EPAYTEST)


class FakeProviders:
    """Stateful stand-in for eSewa's status API and Khalti's initiate/lookup APIs."""

    def __init__(self) -> None:
        self.esewa: dict[str, dict[str, Any]] = {}
        self.khalti: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self.down = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.host}{request.url.path}")
        if self.down:
            raise httpx.ConnectError("provider down")
        if request.url.host == "rc.esewa.com.np":
            ref = request.url.params["transaction_uuid"]
            state = self.esewa.get(ref, {"status": "NOT_FOUND", "ref_id": None})
            return httpx.Response(
                200,
                json={
                    "product_code": "EPAYTEST",
                    "transaction_uuid": ref,
                    "total_amount": state.get("total", float(request.url.params["total_amount"])),
                    "status": state["status"],
                    "ref_id": state["ref_id"],
                },
            )
        if request.url.host == "dev.khalti.com":
            assert request.headers["Authorization"] == "Key test-khalti-key"
            body = json.loads(request.content)
            if request.url.path.endswith("/initiate/"):
                pidx = f"pidx{len(self.khalti) + 1:04d}"
                self.khalti[pidx] = {
                    "status": "Initiated",
                    "total_amount": body["amount"],
                    "transaction_id": None,
                }
                return httpx.Response(
                    200,
                    json={
                        "pidx": pidx,
                        "payment_url": f"https://test-pay.khalti.com/?pidx={pidx}",
                        "expires_at": "2026-11-27T16:26:16+05:45",
                        "expires_in": 1800,
                    },
                )
            found = self.khalti.get(body["pidx"])
            if found is None:
                return httpx.Response(
                    404, json={"detail": "Not found.", "error_key": "validation_error"}
                )
            code = 400 if found["status"] in ("Expired", "User canceled") else 200
            return httpx.Response(
                code, json={"pidx": body["pidx"], "fee": 0, "refunded": False, **found}
            )
        return httpx.Response(404)


@pytest_asyncio.fixture
async def setup(make_api: ApiFactory) -> tuple[FastAPI, AsyncClient, Member, FakeProviders]:
    fake = FakeProviders()
    app, client = await make_api(
        esewa_product_code="EPAYTEST",
        esewa_secret_key=SECRET,
        khalti_secret_key="test-khalti-key",
        gateway_transport=httpx.MockTransport(fake.handler),
    )
    owner = await create_owner(client, "gw")
    await enable_methods(client, owner, ["cash", "esewa", "khalti"])
    return app, client, owner, fake


def esewa_data(fields: dict[str, Any], secret: str = SECRET) -> str:
    signed = "transaction_code,status,total_amount,transaction_uuid,product_code,signed_field_names"
    payload = {**fields, "signed_field_names": signed}
    payload["signature"] = sign(signature_message(payload, signed), secret)
    return base64.b64encode(json.dumps(payload).encode()).decode()


async def start(
    client: AsyncClient, owner: Member, invoice_id: str, provider: str, **extra: Any
) -> httpx.Response:
    return await client.post(
        f"{API}/gyms/{owner.gym_id}/invoices/{invoice_id}/online-payments",
        json={"provider": provider, **extra},
        headers=bearer(owner.token),
    )


def outcome(response: httpx.Response) -> str:
    assert response.status_code == 303
    return parse_qs(urlparse(response.headers["location"]).query)["outcome"][0]


async def test_esewa_checkout_is_signed_server_side(setup: Any) -> None:
    _, client, owner, _ = setup
    sale = await sell(client, owner, price="1500.00")
    started = await start(client, owner, sale["invoice"]["id"], "esewa")
    assert started.status_code == 201, started.text
    body = started.json()
    checkout = body["checkout"]
    assert checkout["method"] == "POST"
    assert checkout["url"] == "https://rc-epay.esewa.com.np/api/epay/main/v2/form"
    fields = checkout["fields"]
    assert (fields["total_amount"], fields["product_code"], fields["transaction_uuid"]) == (
        "1500.00",
        "EPAYTEST",
        body["payment"]["id"],
    )
    assert fields["signature"] == sign(
        signature_message(fields, fields["signed_field_names"]), SECRET
    )
    assert "secret" not in json.dumps(body).lower() and SECRET not in json.dumps(body)
    assert body["payment"]["status"] == "pending"
    # Pending online money is not revenue and is not "paid".
    inv = (
        await client.get(
            f"{API}/gyms/{owner.gym_id}/invoices/{sale['invoice']['id']}",
            headers=bearer(owner.token),
        )
    ).json()
    assert (inv["status"], inv["amount_paid"], inv["pending_amount"]) == (
        "issued",
        "0.00",
        "1500.00",
    )


async def test_forged_success_callback_never_completes_payment(setup: Any) -> None:
    _, client, owner, fake = setup
    sale = await sell(client, owner, price="1500.00")
    payment = (await start(client, owner, sale["invoice"]["id"], "esewa")).json()["payment"]
    fields = {
        "transaction_code": "FAKE1",
        "status": "COMPLETE",
        "total_amount": "1,500.0",
        "transaction_uuid": payment["id"],
        "product_code": "EPAYTEST",
    }

    forged = await client.get(
        f"{API}/payments/esewa/return", params={"data": esewa_data(fields, secret="attacker-guess")}
    )
    assert outcome(forged) == "invalid_signature"
    garbage = await client.get(f"{API}/payments/esewa/return", params={"data": "not-base64!!"})
    assert outcome(garbage) == "invalid_callback"

    # Even a correctly signed "COMPLETE" redirect is not trusted: the status API has no record
    # of a completed payment, so nothing is collected. While the checkout is recent the payer
    # might still be on eSewa's page, so it stays pending rather than failing early...
    signed_but_unpaid = await client.get(
        f"{API}/payments/esewa/return", params={"data": esewa_data(fields)}
    )
    assert outcome(signed_but_unpaid) == "pending"
    # ...and once older than ONLINE_PAYMENT_TIMEOUT_MINUTES, "not found" means failed.
    await db_execute(
        "UPDATE payments SET created_at = now() - interval '2 hours' WHERE id = :id",
        id=payment["id"],
    )
    aged = await client.get(f"{API}/payments/esewa/return", params={"data": esewa_data(fields)})
    assert outcome(aged) == "failed"
    status = await db_scalar("SELECT status FROM payments WHERE id = :id", id=payment["id"])
    assert status == "failed"
    assert fake.calls.count("GET rc.esewa.com.np/api/epay/transaction/status/") == 2
    assert await db_scalar("SELECT amount_paid::text FROM invoices") == "0.00"
    assert (
        await db_scalar(
            "SELECT count(*) FROM payment_gateway_events WHERE outcome = 'invalid_signature'"
        )
        == 1
    )


async def test_verified_esewa_payment_completes_once(setup: Any) -> None:
    _, client, owner, fake = setup
    sale = await sell(client, owner, price="1500.00")
    payment = (await start(client, owner, sale["invoice"]["id"], "esewa")).json()["payment"]
    fake.esewa[payment["id"]] = {"status": "COMPLETE", "ref_id": "0007G36"}
    data = esewa_data(
        {
            "transaction_code": "0007G36",
            "status": "COMPLETE",
            "total_amount": "1,500.0",
            "transaction_uuid": payment["id"],
            "product_code": "EPAYTEST",
        }
    )
    first = await client.get(f"{API}/payments/esewa/return", params={"data": data})
    assert outcome(first) == "completed"
    # Delayed or repeated deliveries (and staff re-checks) change nothing.
    duplicate = await client.get(f"{API}/payments/esewa/return", params={"data": data})
    assert outcome(duplicate) == "already_final"
    recheck = await client.post(
        f"{API}/gyms/{owner.gym_id}/payments/{payment['id']}/verify", headers=bearer(owner.token)
    )
    assert recheck.json()["outcome"] == "already_final"
    detail = recheck.json()["payment"]
    assert (detail["status"], detail["provider_transaction_id"], detail["receipt_number"]) == (
        "completed",
        "0007G36",
        "RCPT-000001",
    )
    assert await db_scalar("SELECT amount_paid::text FROM invoices") == "1500.00"
    assert await db_scalar("SELECT count(*) FROM payments WHERE status = 'completed'") == 1


async def test_amount_mismatch_is_held_for_review(setup: Any) -> None:
    _, client, owner, fake = setup
    sale = await sell(client, owner, price="1500.00")
    payment = (await start(client, owner, sale["invoice"]["id"], "esewa")).json()["payment"]
    fake.esewa[payment["id"]] = {"status": "COMPLETE", "ref_id": "R1", "total": 15.0}
    result = await client.get(
        f"{API}/payments/esewa/return", params={"ref": payment["id"], "result": "failure"}
    )
    assert outcome(result) == "amount_mismatch"
    row_status = await db_scalar("SELECT status FROM payments WHERE id = :id", id=payment["id"])
    assert row_status == "pending"
    assert "Amount mismatch" in await db_scalar(
        "SELECT failure_reason FROM payments WHERE id = :id", id=payment["id"]
    )


async def test_provider_outage_keeps_payment_pending(setup: Any) -> None:
    _, client, owner, fake = setup
    sale = await sell(client, owner, price="1500.00")
    payment = (await start(client, owner, sale["invoice"]["id"], "esewa")).json()["payment"]
    fake.down = True
    result = await client.get(f"{API}/payments/esewa/return", params={"ref": payment["id"]})
    assert outcome(result) == "provider_unreachable"
    assert (
        await db_scalar("SELECT status FROM payments WHERE id = :id", id=payment["id"]) == "pending"
    )


async def test_khalti_return_query_is_never_trusted(setup: Any) -> None:
    _, client, owner, fake = setup
    sale = await sell(client, owner, price="1500.00")
    started = (await start(client, owner, sale["invoice"]["id"], "khalti")).json()
    assert started["checkout"]["method"] == "GET"
    pidx = started["payment"]["provider_reference"]
    assert started["checkout"]["url"] == f"https://test-pay.khalti.com/?pidx={pidx}"
    assert fake.khalti[pidx]["total_amount"] == 150000  # paisa

    # Forged redirect claiming success; the lookup API still says Initiated -> stays pending.
    forged = await client.get(
        f"{API}/payments/khalti/return",
        params={"pidx": pidx, "status": "Completed", "transaction_id": "X"},
    )
    assert outcome(forged) == "pending"
    assert (
        await db_scalar("SELECT status FROM payments WHERE provider_reference = :p", p=pidx)
        == "pending"
    )

    fake.khalti[pidx].update(status="Completed", transaction_id="GFq9PFS7b2iYvL8Lir9oXe")
    done = await client.get(f"{API}/payments/khalti/return", params={"pidx": pidx})
    assert outcome(done) == "completed"
    assert (
        await db_scalar(
            "SELECT provider_transaction_id FROM payments WHERE provider_reference = :p", p=pidx
        )
        == "GFq9PFS7b2iYvL8Lir9oXe"
    )
    unknown = await client.get(f"{API}/payments/khalti/return", params={"pidx": "doesnotexist"})
    assert outcome(unknown) == "unknown_payment"


async def test_khalti_cancelled_payment_fails_and_minimum_amount(setup: Any) -> None:
    _, client, owner, fake = setup
    sale = await sell(client, owner, price="1500.00")
    started = (await start(client, owner, sale["invoice"]["id"], "khalti")).json()
    pidx = started["payment"]["provider_reference"]
    fake.khalti[pidx]["status"] = "User canceled"
    assert (
        outcome(await client.get(f"{API}/payments/khalti/return", params={"pidx": pidx}))
        == "failed"
    )

    small = await sell(client, owner, price="5.00", phone="9800000006")
    too_small = await start(client, owner, small["invoice"]["id"], "khalti")
    assert (too_small.status_code, error_code(too_small)) == (502, "gateway_unavailable")


async def test_unconfigured_or_disabled_gateways(make_api: ApiFactory) -> None:
    _, client = await make_api()  # no credentials
    owner = await create_owner(client, "nogw")
    sale = await sell(client, owner, price="100.00")
    r = await start(client, owner, sale["invoice"]["id"], "esewa")
    assert (r.status_code, error_code(r)) == (409, "gateway_disabled")
    status = (
        await client.get(f"{API}/gyms/{owner.gym_id}/finance/gateways", headers=bearer(owner.token))
    ).json()
    assert [(g["provider"], g["configured"]) for g in status] == [
        ("esewa", False),
        ("khalti", False),
    ]
    ret = await client.get(f"{API}/payments/esewa/return", params={"ref": "x"})
    assert outcome(ret) == "not_configured"


async def test_reconciliation_resolves_abandoned_checkouts(setup: Any) -> None:
    app, client, owner, fake = setup
    from app.jobs import reconcile_online_payments
    from tests.integration.helpers import db_execute

    sale = await sell(client, owner, price="1500.00")
    payment = (await start(client, owner, sale["invoice"]["id"], "esewa")).json()["payment"]
    await db_execute(
        "UPDATE payments SET created_at = now() - interval '10 minutes' WHERE id = :id",
        id=payment["id"],
    )
    fake.esewa[payment["id"]] = {"status": "COMPLETE", "ref_id": "LATE1"}
    settings = app.state.settings
    result = await reconcile_online_payments(
        settings, engine=app.state.engine, transport=httpx.MockTransport(fake.handler)
    )
    assert list(result.values()) == [{"completed": 1}]
    assert (
        await db_scalar("SELECT status FROM payments WHERE id = :id", id=payment["id"])
        == "completed"
    )


async def test_late_provider_success_is_recovered_not_lost(setup: Any) -> None:
    _, client, owner, fake = setup
    sale = await sell(client, owner, price="1500.00")
    payment = (await start(client, owner, sale["invoice"]["id"], "esewa")).json()["payment"]
    pid = payment["id"]
    await db_execute(
        "UPDATE payments SET created_at = now() - interval '2 hours' WHERE id = :id", id=pid
    )
    verify_url = f"{API}/gyms/{owner.gym_id}/payments/{pid}/verify"
    first = await client.post(verify_url, headers=bearer(owner.token))
    assert first.json()["outcome"] == "failed"  # abandoned: no record at eSewa
    # The payer actually finished afterwards; eSewa now reports COMPLETE.
    fake.esewa[pid] = {"status": "COMPLETE", "ref_id": "LATE9"}
    late = await client.post(verify_url, headers=bearer(owner.token))
    assert late.json()["outcome"] == "completed_late"
    assert late.json()["payment"]["status"] == "completed"
    assert await db_scalar("SELECT amount_paid::text FROM invoices") == "1500.00"
    again = await client.post(verify_url, headers=bearer(owner.token))
    assert again.json()["outcome"] == "already_final"


async def test_late_success_that_would_overpay_is_flagged(setup: Any) -> None:
    _, client, owner, fake = setup
    sale = await sell(client, owner, price="1500.00")
    inv = sale["invoice"]["id"]
    payment = (await start(client, owner, inv, "esewa")).json()["payment"]
    pid = payment["id"]
    await db_execute(
        "UPDATE payments SET created_at = now() - interval '2 hours' WHERE id = :id", id=pid
    )
    verify_url = f"{API}/gyms/{owner.gym_id}/payments/{pid}/verify"
    assert (await client.post(verify_url, headers=bearer(owner.token))).json()[
        "outcome"
    ] == "failed"
    cash = await client.post(
        f"{API}/gyms/{owner.gym_id}/invoices/{inv}/payments",
        json={"method": "cash", "amount": "1500.00"},
        headers=bearer(owner.token),
    )
    assert cash.status_code == 201, cash.text
    fake.esewa[pid] = {"status": "COMPLETE", "ref_id": "LATE10"}
    late = await client.post(verify_url, headers=bearer(owner.token))
    assert late.json()["outcome"] == "late_completion_review"
    assert late.json()["payment"]["status"] == "failed"
    reason = await db_scalar("SELECT failure_reason FROM payments WHERE id = :id", id=pid)
    assert "Refund the payer" in reason and "LATE10" in reason
    assert await db_scalar("SELECT amount_paid::text FROM invoices") == "1500.00"  # no overpay
