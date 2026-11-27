"""Offline payments, bank-transfer verification, refunds, idempotency and invoices."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest_asyncio
from httpx import AsyncClient

from tests.integration.helpers import (
    API,
    Member,
    bearer,
    create_owner,
    db_execute,
    db_scalar,
    enable_methods,
    error_code,
    pay,
    sell,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@pytest_asyncio.fixture
async def owner(client: AsyncClient) -> Member:
    return await create_owner(client, "pay")


def url(owner: Member, path: str) -> str:
    return f"{API}/gyms/{owner.gym_id}{path}"


async def invoice(client: AsyncClient, owner: Member, invoice_id: str) -> dict[str, Any]:
    response = await client.get(url(owner, f"/invoices/{invoice_id}"), headers=bearer(owner.token))
    return dict(response.json())


async def test_sale_issues_invoice_with_snapshot_and_numbering(
    client: AsyncClient, owner: Member
) -> None:
    first = await sell(client, owner, price="1500.00", discount="100.50")
    second = await sell(client, owner, phone="9800000002")
    inv = await invoice(client, owner, first["invoice"]["id"])
    assert (inv["invoice_number"], second["invoice"]["invoice_number"]) == (
        "INV-000001",
        "INV-000002",
    )
    assert inv["status"] == "issued"
    assert (inv["subtotal"], inv["discount_total"], inv["tax_amount"], inv["total"]) == (
        "1500.00",
        "100.50",
        "0.00",
        "1399.50",
    )
    assert (inv["amount_paid"], inv["balance_due"]) == ("0.00", "1399.50")
    assert inv["member_code"] == first["member"]["member_code"]
    assert len(inv["items"]) == 1 and "membership" in inv["items"][0]["description"]
    assert first["subscription"]["payment_status"] == "unpaid"


async def test_configurable_tax_is_applied_with_half_up_rounding(
    client: AsyncClient, owner: Member
) -> None:
    await enable_methods(
        client, owner, ["cash"], tax_rate="13.00", tax_label="VAT", invoice_prefix="GYM-"
    )
    sale = await sell(client, owner, price="999.99", discount="0.04")
    inv = await invoice(client, owner, sale["invoice"]["id"])
    # taxable 999.95 x 13% = 129.9935 -> 129.99
    assert (
        inv["taxable_amount"],
        inv["tax_label"],
        inv["tax_rate"],
        inv["tax_amount"],
        inv["total"],
    ) == (
        "999.95",
        "VAT",
        "13.00",
        "129.99",
        "1129.94",
    )
    assert inv["invoice_number"] == "GYM-000001"
    assert Decimal(inv["taxable_amount"]) + Decimal(inv["tax_amount"]) == Decimal(inv["total"])


async def test_full_partial_and_multiple_cash_payments(client: AsyncClient, owner: Member) -> None:
    sale = await sell(client, owner, price="1000.00")
    inv_id = sale["invoice"]["id"]
    first = await pay(client, owner, inv_id, "300.10", notes="First instalment")
    assert first.status_code == 201, first.text
    body = first.json()
    assert (body["status"], body["receipt_number"], body["amount"]) == (
        "completed",
        "RCPT-000001",
        "300.10",
    )
    inv = await invoice(client, owner, inv_id)
    assert (inv["status"], inv["amount_paid"], inv["balance_due"]) == (
        "partially_paid",
        "300.10",
        "699.90",
    )

    second = await pay(client, owner, inv_id, "699.90")
    assert second.json()["receipt_number"] == "RCPT-000002"
    inv = await invoice(client, owner, inv_id)
    assert (inv["status"], inv["amount_paid"], inv["balance_due"]) == ("paid", "1000.00", "0.00")
    sub_status = await db_scalar(
        "SELECT payment_status FROM member_subscriptions WHERE id = :id",
        id=sale["subscription"]["id"],
    )
    assert sub_status == "paid"
    history = (
        await client.get(
            url(owner, "/payments"),
            params={"member_id": sale["member"]["id"]},
            headers=bearer(owner.token),
        )
    ).json()
    assert history["total"] == 2


async def test_overpayment_and_invalid_amounts_are_rejected(
    client: AsyncClient, owner: Member
) -> None:
    sale = await sell(client, owner, price="500.00")
    inv_id = sale["invoice"]["id"]
    over = await pay(client, owner, inv_id, "500.01")
    assert (over.status_code, error_code(over)) == (422, "overpayment")
    for amount in ("0", "-5", "10.001", "abc"):
        bad = await pay(client, owner, inv_id, amount)
        assert bad.status_code == 422, amount
    await pay(client, owner, inv_id, "500.00")
    again = await pay(client, owner, inv_id, "0.01")
    assert (again.status_code, error_code(again)) == (422, "overpayment")


async def test_bank_transfer_pending_then_approved(client: AsyncClient, owner: Member) -> None:
    sale = await sell(client, owner, price="2000.00")
    inv_id = sale["invoice"]["id"]
    missing_ref = await pay(client, owner, inv_id, "2000.00", method="bank_transfer")
    assert (missing_ref.status_code, error_code(missing_ref)) == (422, "reference_required")
    created = await pay(
        client, owner, inv_id, "2000.00", method="bank_transfer", reference="nabil 12345 xyz"
    )
    assert created.status_code == 201
    payment = created.json()
    assert (
        payment["status"],
        payment["reference"],
        payment["receipt_number"],
        payment["paid_at"],
    ) == (
        "pending",
        "NABIL12345XYZ",
        None,
        None,
    )
    inv = await invoice(client, owner, inv_id)
    assert (inv["status"], inv["amount_paid"], inv["pending_amount"]) == (
        "issued",
        "0.00",
        "2000.00",
    )
    # Pending money is reserved: a cash payment on top would overpay.
    assert error_code(await pay(client, owner, inv_id, "1.00")) == "overpayment"

    proof = await client.put(
        url(owner, f"/payments/{payment['id']}/proof"),
        files={"file": ("slip.png", PNG, "image/png")},
        headers=bearer(owner.token),
    )
    assert proof.status_code == 200 and proof.json()["has_proof"] is True

    approved = await client.post(
        url(owner, f"/payments/{payment['id']}/approve"), headers=bearer(owner.token)
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert (body["status"], body["verified_by_user_id"], body["receipt_number"]) == (
        "completed",
        owner.user_id,
        "RCPT-000001",
    )
    assert (await invoice(client, owner, inv_id))["status"] == "paid"
    twice = await client.post(
        url(owner, f"/payments/{payment['id']}/approve"), headers=bearer(owner.token)
    )
    assert (twice.status_code, error_code(twice)) == (409, "payment_not_pending")


async def test_bank_transfer_rejection_and_duplicate_reference(
    client: AsyncClient, owner: Member
) -> None:
    a = await sell(client, owner, price="1000.00")
    b = await sell(client, owner, price="1000.00", phone="9800000003")
    first = (
        await pay(
            client, owner, a["invoice"]["id"], "1000.00", method="bank_transfer", reference="REF-1"
        )
    ).json()
    dup = await pay(
        client, owner, b["invoice"]["id"], "1000.00", method="bank_transfer", reference="ref-1"
    )
    assert (dup.status_code, error_code(dup)) == (409, "duplicate_reference")

    no_reason = await client.post(
        url(owner, f"/payments/{first['id']}/reject"), json={}, headers=bearer(owner.token)
    )
    assert no_reason.status_code == 422
    rejected = await client.post(
        url(owner, f"/payments/{first['id']}/reject"),
        json={"reason": "Not in bank statement"},
        headers=bearer(owner.token),
    )
    assert rejected.status_code == 200
    assert (rejected.json()["status"], rejected.json()["failure_reason"]) == (
        "failed",
        "Rejected: Not in bank statement",
    )
    # A rejected reference can be used again (e.g. after correcting a typo).
    assert (
        await pay(
            client, owner, b["invoice"]["id"], "1000.00", method="bank_transfer", reference="REF-1"
        )
    ).status_code == 201


async def test_idempotency_key_prevents_duplicates(client: AsyncClient, owner: Member) -> None:
    sale = await sell(client, owner, price="1000.00")
    inv_id = sale["invoice"]["id"]
    headers = {**bearer(owner.token), "Idempotency-Key": "desk-7f3a9c21"}
    first = await client.post(
        url(owner, f"/invoices/{inv_id}/payments"),
        json={"method": "cash", "amount": "400.00"},
        headers=headers,
    )
    replay = await client.post(
        url(owner, f"/invoices/{inv_id}/payments"),
        json={"method": "cash", "amount": "400.00"},
        headers=headers,
    )
    assert (first.status_code, replay.status_code) == (201, 200)
    assert first.json()["id"] == replay.json()["id"]
    assert await db_scalar("SELECT count(*) FROM payments") == 1
    assert (await invoice(client, owner, inv_id))["amount_paid"] == "400.00"
    misuse = await client.post(
        url(owner, f"/invoices/{inv_id}/payments"),
        json={"method": "cash", "amount": "100.00"},
        headers=headers,
    )
    assert (misuse.status_code, error_code(misuse)) == (409, "idempotency_key_reused")


async def test_refunds_partial_then_full(client: AsyncClient, owner: Member) -> None:
    sale = await sell(client, owner, price="1000.00")
    inv_id = sale["invoice"]["id"]
    payment = (await pay(client, owner, inv_id, "1000.00")).json()
    refund_url = url(owner, f"/payments/{payment['id']}/refunds")
    partial = await client.post(
        refund_url,
        json={"amount": "250.25", "reason": "Injury - 1 week unused"},
        headers=bearer(owner.token),
    )
    assert partial.status_code == 201, partial.text
    body = partial.json()
    assert (body["status"], body["refunded_amount"], body["net_amount"]) == (
        "partially_refunded",
        "250.25",
        "749.75",
    )
    inv = await invoice(client, owner, inv_id)
    assert (inv["status"], inv["amount_paid"], inv["balance_due"]) == (
        "partially_paid",
        "749.75",
        "250.25",
    )

    too_much = await client.post(
        refund_url, json={"amount": "749.76", "reason": "x"}, headers=bearer(owner.token)
    )
    assert (too_much.status_code, error_code(too_much)) == (422, "refund_exceeds_payment")
    full = await client.post(
        refund_url,
        json={"amount": "749.75", "reason": "Membership cancelled"},
        headers=bearer(owner.token),
    )
    assert full.json()["status"] == "refunded"
    assert [r["amount"] for r in full.json()["refunds"]] == ["250.25", "749.75"]
    again = await client.post(
        refund_url, json={"amount": "1.00", "reason": "x"}, headers=bearer(owner.token)
    )
    assert (again.status_code, error_code(again)) == (409, "payment_not_refundable")

    # The fully refunded invoice can now be cancelled; the payment record remains.
    cancel = await client.post(
        url(owner, f"/invoices/{inv_id}/cancel"),
        json={"reason": "Member left"},
        headers=bearer(owner.token),
    )
    assert cancel.json()["status"] == "cancelled"
    assert await db_scalar("SELECT count(*) FROM payments") == 1
    assert await db_scalar("SELECT count(*) FROM payment_refunds") == 2


async def test_cancel_rules_and_failed_state(client: AsyncClient, owner: Member) -> None:
    sale = await sell(client, owner, price="1000.00")
    inv_id = sale["invoice"]["id"]
    await pay(client, owner, inv_id, "100.00")
    blocked = await client.post(
        url(owner, f"/invoices/{inv_id}/cancel"), json={"reason": "x"}, headers=bearer(owner.token)
    )
    assert (blocked.status_code, error_code(blocked)) == (409, "invoice_has_payments")
    pending = (
        await pay(client, owner, inv_id, "100.00", method="bank_transfer", reference="R9")
    ).json()
    withdrawn = await client.post(
        url(owner, f"/payments/{pending['id']}/cancel"),
        json={"reason": "Typed twice"},
        headers=bearer(owner.token),
    )
    assert withdrawn.json()["status"] == "cancelled"
    completed = (
        await client.get(
            url(owner, "/payments"), params={"status": "completed"}, headers=bearer(owner.token)
        )
    ).json()
    assert completed["total"] == 1


async def test_cancelling_unpaid_subscription_cancels_invoice(
    client: AsyncClient, owner: Member
) -> None:
    sale = await sell(client, owner, price="1000.00")
    await client.post(
        url(owner, f"/subscriptions/{sale['subscription']['id']}/cancel"),
        json={"reason": "Changed mind"},
        headers=bearer(owner.token),
    )
    assert (await invoice(client, owner, sale["invoice"]["id"]))["status"] == "cancelled"


async def test_overdue_status_filters_and_historical_integrity(
    client: AsyncClient, owner: Member
) -> None:
    sale = await sell(client, owner, price="1000.00", full_name="Original Name")
    inv_id = sale["invoice"]["id"]
    await db_execute(
        "UPDATE invoices SET issue_date = current_date - 20, due_date = current_date - 10 "
        "WHERE id = :id",
        id=inv_id,
    )
    assert (await invoice(client, owner, inv_id))["status"] == "overdue"
    overdue = (
        await client.get(
            url(owner, "/invoices"), params={"status": "overdue"}, headers=bearer(owner.token)
        )
    ).json()
    assert [i["id"] for i in overdue["items"]] == [inv_id]

    # Later profile and plan changes never alter the issued invoice.
    await client.patch(
        url(owner, f"/members/{sale['member']['id']}"),
        json={"full_name": "Renamed Member"},
        headers=bearer(owner.token),
    )
    await client.patch(
        url(owner, f"/plans/{sale['subscription']['plan_id']}"),
        json={"price": "9999.00"},
        headers=bearer(owner.token),
    )
    inv = await invoice(client, owner, inv_id)
    assert (inv["member_name"], inv["total"]) == ("Original Name", "1000.00")

    adjusted = await client.patch(
        url(owner, f"/invoices/{inv_id}"),
        json={"due_date": "2099-01-01", "notes": "Extended"},
        headers=bearer(owner.token),
    )
    assert adjusted.json()["status"] == "issued"
    assert await db_scalar("SELECT count(*) FROM audit_logs WHERE action = 'invoice.updated'") == 1


async def test_invoice_and_receipt_pdfs(client: AsyncClient, owner: Member) -> None:
    sale = await sell(client, owner, price="1200.00")
    inv_id = sale["invoice"]["id"]
    payment = (await pay(client, owner, inv_id, "1200.00")).json()
    inv_pdf = await client.get(
        url(owner, f"/invoices/{inv_id}/pdf"),
        params={"download": "true"},
        headers=bearer(owner.token),
    )
    assert inv_pdf.status_code == 200
    assert inv_pdf.headers["content-type"] == "application/pdf"
    assert inv_pdf.content.startswith(b"%PDF-")
    assert 'attachment; filename="INV-000001.pdf"' in inv_pdf.headers["content-disposition"]
    receipt = await client.get(
        url(owner, f"/payments/{payment['id']}/receipt.pdf"), headers=bearer(owner.token)
    )
    assert receipt.status_code == 200 and receipt.content.startswith(b"%PDF-")

    pending = await sell(client, owner, price="10.00", phone="9800000004")
    p2 = (
        await pay(
            client, owner, pending["invoice"]["id"], "10.00", method="bank_transfer", reference="Z1"
        )
    ).json()
    no_receipt = await client.get(
        url(owner, f"/payments/{p2['id']}/receipt.pdf"), headers=bearer(owner.token)
    )
    assert (no_receipt.status_code, error_code(no_receipt)) == (409, "no_receipt")


async def test_disabled_methods_and_other_labels(client: AsyncClient, owner: Member) -> None:
    sale = await sell(client, owner, price="100.00")
    inv_id = sale["invoice"]["id"]
    await enable_methods(client, owner, ["cash", "other"], other_method_labels=["Card terminal"])
    off = await pay(client, owner, inv_id, "10.00", method="bank_transfer", reference="Q1")
    assert (off.status_code, error_code(off)) == (409, "method_disabled")
    unknown = await pay(client, owner, inv_id, "10.00", method="other", method_label="Crypto")
    assert (unknown.status_code, error_code(unknown)) == (422, "invalid_method_label")
    card = await pay(client, owner, inv_id, "10.00", method="other", method_label="Card terminal")
    assert (card.status_code, card.json()["method_label"]) == (201, "Card terminal")
