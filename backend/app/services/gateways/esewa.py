"""eSewa ePay v2 adapter, per https://developer.esewa.com.np/pages/Epay (read 2026-11-27).

* Checkout: browser POSTs a form to {form_url} with amount, tax_amount, total_amount,
  transaction_uuid, product_code, product_service_charge, product_delivery_charge,
  success_url, failure_url, signed_field_names and signature.
* Signature: base64(HMAC-SHA256(secret, "total_amount=..,transaction_uuid=..,product_code=..")),
  fields in the order given by signed_field_names.
* Success redirect: `data` query parameter = base64 JSON (transaction_code, status, total_amount,
  transaction_uuid, product_code, signed_field_names, signature); its signature is verified the
  same way.
* Status check (authoritative): GET {status_url}?product_code=&total_amount=&transaction_uuid=
  -> status COMPLETE | PENDING | FULL_REFUND | PARTIAL_REFUND | AMBIGUOUS | NOT_FOUND | CANCELED.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx

from app.core.money import parse_provider_amount, q2
from app.services.gateways.base import (
    DEFAULT_ABANDON_AFTER,
    Checkout,
    CheckoutRequest,
    GatewayError,
    GatewayNotConfigured,
    Verification,
    VerificationState,
)

URLS = {
    "sandbox": {
        "form": "https://rc-epay.esewa.com.np/api/epay/main/v2/form",
        "status": "https://rc.esewa.com.np/api/epay/transaction/status/",
    },
    "production": {
        "form": "https://epay.esewa.com.np/api/epay/main/v2/form",
        "status": "https://esewa.com.np/api/epay/transaction/status/",
    },
}
REQUEST_SIGNED_FIELDS = "total_amount,transaction_uuid,product_code"

_STATES = {
    "COMPLETE": VerificationState.COMPLETED,
    "PENDING": VerificationState.PENDING,
    "AMBIGUOUS": VerificationState.PENDING,  # "Payment is at halt state": hold, never complete
    "NOT_FOUND": VerificationState.NOT_FOUND,  # session expired - or not paid yet
    "CANCELED": VerificationState.FAILED,
    "FULL_REFUND": VerificationState.REFUNDED,
    "PARTIAL_REFUND": VerificationState.REFUNDED,
}


def sign(message: str, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def signature_message(values: dict[str, Any], signed_field_names: str) -> str:
    return ",".join(f"{name}={values.get(name, '')}" for name in signed_field_names.split(","))


def amount_text(amount: Decimal) -> str:
    """eSewa amounts are plain decimal strings; the same string is signed and submitted."""
    return f"{q2(amount):.2f}"


class InvalidEsewaPayload(GatewayError):
    def __init__(self, message: str, claimed_reference: str | None = None) -> None:
        super().__init__(message)
        # UNTRUSTED: only used to attach the rejected callback to an audit record.
        self.claimed_reference = claimed_reference


class EsewaGateway:
    name = "esewa"

    def __init__(
        self,
        *,
        product_code: str | None,
        secret_key: str | None,
        environment: str,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
        abandon_after: timedelta = DEFAULT_ABANDON_AFTER,
    ) -> None:
        self.abandon_after = abandon_after
        self._product_code = product_code
        self._secret = secret_key
        self._environment = environment
        self._urls = URLS[environment]
        self._timeout = timeout
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._product_code and self._secret)

    @property
    def environment(self) -> str:
        return self._environment

    def _require(self) -> tuple[str, str]:
        if not self._product_code or not self._secret:
            raise GatewayNotConfigured(
                "eSewa is not configured (ESEWA_PRODUCT_CODE / ESEWA_SECRET_KEY)."
            )
        return self._product_code, self._secret

    async def start_checkout(self, request: CheckoutRequest) -> tuple[Checkout, str]:
        product_code, secret = self._require()
        total = amount_text(request.amount)
        transaction_uuid = request.payment_id  # UUID: alphanumeric and hyphens only, as required
        fields = {
            "amount": total,
            "tax_amount": "0",  # any tax is already part of our invoice total
            "total_amount": total,
            "transaction_uuid": transaction_uuid,
            "product_code": product_code,
            "product_service_charge": "0",
            "product_delivery_charge": "0",
            "success_url": request.return_url,
            "failure_url": request.failure_url,
            "signed_field_names": REQUEST_SIGNED_FIELDS,
        }
        fields["signature"] = sign(signature_message(fields, REQUEST_SIGNED_FIELDS), secret)
        return Checkout(method="POST", url=self._urls["form"], fields=fields), transaction_uuid

    def decode_return_payload(self, data: str) -> dict[str, Any]:
        """Decode and signature-check the `data` parameter of the success redirect. A valid
        signature is necessary but NOT sufficient: the status API is still consulted."""
        _, secret = self._require()
        try:
            padded = data + "=" * (-len(data) % 4)
            payload = json.loads(base64.b64decode(padded, validate=False).decode("utf-8"))
        except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
            raise InvalidEsewaPayload("Malformed eSewa response payload.") from exc
        if not isinstance(payload, dict):
            raise InvalidEsewaPayload("Malformed eSewa response payload.")
        claimed = payload.get("transaction_uuid")
        claimed_ref = claimed if isinstance(claimed, str) else None
        signed = payload.get("signed_field_names")
        signature = payload.get("signature")
        if not isinstance(signed, str) or not isinstance(signature, str) or not signed:
            raise InvalidEsewaPayload("eSewa response is not signed.", claimed_ref)
        expected = sign(signature_message(payload, signed), secret)
        if not hmac.compare_digest(expected, signature):
            raise InvalidEsewaPayload("eSewa response signature is invalid.", claimed_ref)
        if payload.get("product_code") != self._product_code:
            raise InvalidEsewaPayload("eSewa response is for a different merchant.", claimed_ref)
        return payload

    async def verify(self, *, provider_reference: str, amount: Decimal) -> Verification:
        product_code, _ = self._require()
        params = {
            "product_code": product_code,
            "total_amount": amount_text(amount),
            "transaction_uuid": provider_reference,
        }
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.get(self._urls["status"], params=params)
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise GatewayError(f"eSewa status check failed: {type(exc).__name__}") from exc
        if not isinstance(body, dict) or "status" not in body:
            # e.g. {"code": 0, "error_message": "Service is currently unavailable"}
            raise GatewayError(f"eSewa status check unavailable (HTTP {response.status_code}).")
        status = str(body.get("status"))
        state = _STATES.get(status, VerificationState.PENDING)
        return Verification(
            state=state,
            provider_status=status,
            provider_transaction_id=body.get("ref_id"),
            amount=parse_provider_amount(body.get("total_amount")),
            details={
                "status": status,
                "ref_id": body.get("ref_id"),
                "total_amount": str(body.get("total_amount")),
            },
        )
