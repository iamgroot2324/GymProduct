"""Khalti Web Checkout (KPG-2) adapter, per https://docs.khalti.com/khalti-epayment/
(read 2026-11-27).

* Initiate: POST {base}/epayment/initiate/ with header `Authorization: Key <secret>` and JSON
  {return_url, website_url, amount (paisa), purchase_order_id, purchase_order_name,
  customer_info} -> {pidx, payment_url, expires_at, expires_in}. Minimum amount: 1000 paisa.
* The browser returns to return_url with query parameters (pidx, status, transaction_id, ...).
  The docs instruct: "use the lookup API for the final validation of the transaction".
* Lookup: POST {base}/epayment/lookup/ {pidx} -> status Completed | Pending | Initiated |
  Refunded | Partially refunded | Expired | User canceled. "Only the status with Completed must
  be treated as success."
* Sandbox keys are issued per merchant at https://test-admin.khalti.com (none are public).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx

from app.core.money import q2, to_paisa
from app.services.gateways.base import (
    DEFAULT_ABANDON_AFTER,
    Checkout,
    CheckoutRequest,
    GatewayError,
    GatewayNotConfigured,
    Verification,
    VerificationState,
)

BASE_URLS = {"sandbox": "https://dev.khalti.com/api/v2", "production": "https://khalti.com/api/v2"}
MIN_AMOUNT_PAISA = 1000

_STATES = {
    "Completed": VerificationState.COMPLETED,
    "Pending": VerificationState.PENDING,
    "Initiated": VerificationState.PENDING,
    "Expired": VerificationState.FAILED,
    "User canceled": VerificationState.FAILED,
    "Refunded": VerificationState.REFUNDED,
    "Partially refunded": VerificationState.REFUNDED,
}


class KhaltiGateway:
    name = "khalti"

    def __init__(
        self,
        *,
        secret_key: str | None,
        environment: str,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
        abandon_after: timedelta = DEFAULT_ABANDON_AFTER,
    ) -> None:
        self.abandon_after = abandon_after
        self._secret = secret_key
        self._environment = environment
        self._base = BASE_URLS[environment]
        self._timeout = timeout
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._secret)

    @property
    def environment(self) -> str:
        return self._environment

    def _headers(self) -> dict[str, str]:
        if not self._secret:
            raise GatewayNotConfigured("Khalti is not configured (KHALTI_SECRET_KEY).")
        return {"Authorization": f"Key {self._secret}", "Content-Type": "application/json"}

    async def _post(self, path: str, payload: dict[str, Any]) -> tuple[int, Any]:
        headers = self._headers()
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.post(f"{self._base}{path}", json=payload, headers=headers)
            return response.status_code, response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise GatewayError(f"Khalti request failed: {type(exc).__name__}") from exc

    async def start_checkout(self, request: CheckoutRequest) -> tuple[Checkout, str]:
        paisa = to_paisa(request.amount)
        if paisa < MIN_AMOUNT_PAISA:
            raise GatewayError("Khalti requires an amount of at least Rs. 10.")
        customer = {
            key: value
            for key, value in {
                "name": request.customer_name,
                "email": request.customer_email,
                "phone": request.customer_phone,
            }.items()
            if value
        }
        payload: dict[str, Any] = {
            "return_url": request.return_url,
            "website_url": request.website_url,
            "amount": paisa,
            "purchase_order_id": request.payment_id,
            "purchase_order_name": request.order_name[:100],
        }
        if customer:
            payload["customer_info"] = customer
        status_code, body = await self._post("/epayment/initiate/", payload)
        if status_code != 200 or not isinstance(body, dict) or "pidx" not in body:
            detail = body.get("detail") if isinstance(body, dict) else None
            raise GatewayError(
                f"Khalti initiate rejected (HTTP {status_code}): {detail or 'unexpected response'}"
            )
        return Checkout(method="GET", url=str(body["payment_url"])), str(body["pidx"])

    async def verify(self, *, provider_reference: str, amount: Decimal) -> Verification:
        status_code, body = await self._post("/epayment/lookup/", {"pidx": provider_reference})
        # Expired / User canceled are reported with HTTP 400 but still carry a status.
        if not isinstance(body, dict) or "status" not in body:
            raise GatewayError(f"Khalti lookup failed (HTTP {status_code}).")
        status = str(body["status"])
        total = body.get("total_amount")
        verified_amount = q2(Decimal(int(total)) / 100) if isinstance(total, int) else None
        return Verification(
            state=_STATES.get(status, VerificationState.PENDING),
            provider_status=status,
            provider_transaction_id=body.get("transaction_id"),
            amount=verified_amount,
            details={
                "status": status,
                "transaction_id": body.get("transaction_id"),
                "total_amount": total,
            },
        )
