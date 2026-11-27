"""Exact money arithmetic. Every amount is a Decimal with 2 places; floats are never used."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def q2(value: Decimal) -> Decimal:
    """Round to cents, half-up (the conventional commercial rounding)."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def percent_of(amount: Decimal, rate_percent: Decimal) -> Decimal:
    return q2(amount * rate_percent / Decimal(100))


def parse_provider_amount(raw: object) -> Decimal | None:
    """Parse an amount reported by a gateway. eSewa's redirect payload formats amounts like
    "1,000.0"; its status API returns numbers. Never goes through float."""
    if raw is None:
        return None
    text = str(raw).replace(",", "").strip()
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    return q2(value)


def to_paisa(amount: Decimal) -> int:
    """Khalti expects integer paisa (1 NPR = 100 paisa)."""
    return int((q2(amount) * 100).to_integral_value())


def format_amount(amount: Decimal) -> str:
    """ "1234567.5" -> "1,234,567.50" for documents and emails."""
    return f"{q2(amount):,.2f}"
