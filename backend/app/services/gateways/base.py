"""Payment gateway abstraction.

Security model (applies to every adapter):
* A browser returning to our callback URL proves nothing. The only thing that can complete a
  payment is a server-to-server verification call to the provider (eSewa status API, Khalti
  lookup API), and the verified amount must equal the expected amount.
* Credentials come from the environment and are never sent to clients or logged.
* Neither eSewa ePay v2 nor Khalti Web Checkout (KPG-2) documents signed server-to-server
  webhooks; both use a browser redirect plus a server-side verification API. eSewa's
  redirect payload is HMAC-signed and that signature is verified as an additional check.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol


class VerificationState(StrEnum):
    COMPLETED = "completed"  # provider confirms success: deliver the service
    PENDING = "pending"  # not final (or ambiguous): hold, check again later
    FAILED = "failed"  # expired or cancelled by the user: no money taken
    # The provider has no record of a finished payment. Inconclusive while the payer may
    # still be on the provider's page; final once the payment is older than abandon_after.
    NOT_FOUND = "not_found"
    REFUNDED = "refunded"  # reversed at the provider


@dataclass(frozen=True, slots=True)
class Checkout:
    """How the browser should be sent to the provider."""

    method: str  # "POST" (auto-submitting form) or "GET" (plain redirect)
    url: str
    fields: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Verification:
    state: VerificationState
    provider_status: str | None
    provider_transaction_id: str | None
    amount: Decimal | None
    details: dict[str, Any] = field(default_factory=dict)


class GatewayError(Exception):
    """The provider could not be reached or answered unexpectedly (retry later)."""


class GatewayNotConfigured(GatewayError):
    pass


@dataclass(frozen=True, slots=True)
class CheckoutRequest:
    payment_id: str  # our payment id; used as the merchant order id
    amount: Decimal
    order_name: str
    return_url: str
    failure_url: str
    website_url: str
    customer_name: str | None = None
    customer_email: str | None = None
    customer_phone: str | None = None


DEFAULT_ABANDON_AFTER = timedelta(minutes=60)


class PaymentGateway(Protocol):
    name: str
    # How long an unanswered checkout may stay pending before "not found" means failed.
    abandon_after: timedelta

    @property
    def configured(self) -> bool: ...

    @property
    def environment(self) -> str: ...

    async def start_checkout(self, request: CheckoutRequest) -> tuple[Checkout, str]:
        """Return the browser checkout and the provider reference to store."""
        ...

    async def verify(self, *, provider_reference: str, amount: Decimal) -> Verification: ...
