"""Pure unit tests for QR payload parsing (no database)."""

from __future__ import annotations

import pytest

from app.services.attendance import QR_PREFIX, _token_from_payload


def test_valid_payload_yields_token() -> None:
    assert _token_from_payload("gnx1.AbC-_123") == "AbC-_123"
    assert _token_from_payload("  gnx1.abc  ") == "abc"
    assert QR_PREFIX == "gnx1."


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "gnx1.",
        "abc",
        "gnx2.abc",
        "GNX1.abc",
        "gnx1.abc def",
        "gnx1.abc/../x",
        "gnx1.<script>",
        "gnx1." + "a" * 200,
        "https://evil.example/?gnx1.abc",
    ],
)
def test_invalid_payloads_are_rejected(payload: str) -> None:
    assert _token_from_payload(payload) is None
