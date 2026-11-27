"""Pure unit tests: money arithmetic and gateway signing/decoding (no network, no database)."""

from __future__ import annotations

import base64
import json
from decimal import Decimal

import pytest

from app.core.money import format_amount, parse_provider_amount, percent_of, q2, to_paisa
from app.services.gateways.esewa import (
    EsewaGateway,
    InvalidEsewaPayload,
    amount_text,
    sign,
    signature_message,
)

SECRET = "8gBm/:&EnhH.1/q"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1.005", "1.01"), ("1.004", "1.00"), ("2.675", "2.68"), ("-1.005", "-1.01"), ("0", "0.00")],
)
def test_q2_rounds_half_up(value: str, expected: str) -> None:
    assert q2(Decimal(value)) == Decimal(expected)


def test_percent_and_formatting() -> None:
    assert percent_of(Decimal("1327.43"), Decimal("13")) == Decimal("172.57")
    assert percent_of(Decimal("100"), Decimal("0")) == Decimal("0.00")
    assert format_amount(Decimal("1234567.5")) == "1,234,567.50"
    assert to_paisa(Decimal("10.00")) == 1000
    assert to_paisa(Decimal("1500.5")) == 150050


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,000.0", Decimal("1000.00")),
        (100, Decimal("100.00")),
        (100.5, Decimal("100.50")),
        ("15", Decimal("15.00")),
        (None, None),
        ("abc", None),
        (True, None),
        ("", None),
    ],
)
def test_parse_provider_amount(raw: object, expected: Decimal | None) -> None:
    assert parse_provider_amount(raw) == expected


def test_hmac_matches_rfc4231_vector() -> None:
    # RFC 4231 test case 2 (HMAC-SHA256, key "Jefe"), base64 encoded as eSewa requires.
    expected = base64.b64encode(
        bytes.fromhex("5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843")
    ).decode()
    assert sign("what do ya want for nothing?", "Jefe") == expected


def test_signature_message_uses_signed_field_order() -> None:
    values = {
        "product_code": "EPAYTEST",
        "total_amount": "100.00",
        "transaction_uuid": "abc",
        "x": "ignored",
    }
    message = signature_message(values, "total_amount,transaction_uuid,product_code")
    assert message == "total_amount=100.00,transaction_uuid=abc,product_code=EPAYTEST"
    assert amount_text(Decimal("1500")) == "1500.00"


def gateway(product: str = "EPAYTEST") -> EsewaGateway:
    return EsewaGateway(product_code=product, secret_key=SECRET, environment="sandbox", timeout=5)


def encode(payload: dict[str, object]) -> str:
    return base64.b64encode(json.dumps(payload).encode()).decode()


def signed_payload(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "transaction_code": "000AWEO",
        "status": "COMPLETE",
        "total_amount": "1,000.0",
        "transaction_uuid": "250610-162413",
        "product_code": "EPAYTEST",
        "signed_field_names": (
            "transaction_code,status,total_amount,transaction_uuid,product_code,signed_field_names"
        ),
    }
    fields["signature"] = sign(signature_message(fields, str(fields["signed_field_names"])), SECRET)
    fields.update(overrides)
    return fields


def test_decode_accepts_valid_signature() -> None:
    payload = gateway().decode_return_payload(encode(signed_payload()))
    assert payload["transaction_uuid"] == "250610-162413"


@pytest.mark.parametrize(
    "tamper",
    [
        {"total_amount": "1.0"},
        {"status": "COMPLETE", "signature": "AAAA"},
        {"signature": None},
        {"signed_field_names": ""},
    ],
)
def test_decode_rejects_tampering(tamper: dict[str, object]) -> None:
    with pytest.raises(InvalidEsewaPayload) as info:
        gateway().decode_return_payload(encode(signed_payload(**tamper)))
    assert info.value.claimed_reference == "250610-162413"


def test_decode_rejects_other_merchant_and_garbage() -> None:
    with pytest.raises(InvalidEsewaPayload):
        gateway(product="OTHER").decode_return_payload(encode(signed_payload()))
    for junk in ("%%%", encode({"a": 1}), base64.b64encode(b"[1,2]").decode()):
        with pytest.raises(InvalidEsewaPayload):
            gateway().decode_return_payload(junk)
