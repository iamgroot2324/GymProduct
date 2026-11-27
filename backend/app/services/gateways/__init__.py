"""Gateway registry. Adapters are built from environment settings; tests inject an HTTP
transport (httpx.MockTransport) through `app.state.gateway_transport`."""

from __future__ import annotations

from datetime import timedelta

import httpx

from app.core.config import Settings
from app.services.gateways.base import PaymentGateway
from app.services.gateways.esewa import EsewaGateway
from app.services.gateways.khalti import KhaltiGateway


def build_gateways(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> dict[str, PaymentGateway]:
    abandon_after = timedelta(minutes=settings.online_payment_timeout_minutes)
    return {
        "esewa": EsewaGateway(
            product_code=settings.esewa_product_code,
            secret_key=settings.esewa_secret_key.get_secret_value()
            if settings.esewa_secret_key
            else None,
            environment=settings.esewa_environment,
            timeout=settings.gateway_timeout_seconds,
            transport=transport,
            abandon_after=abandon_after,
        ),
        "khalti": KhaltiGateway(
            secret_key=settings.khalti_secret_key.get_secret_value()
            if settings.khalti_secret_key
            else None,
            environment=settings.khalti_environment,
            timeout=settings.gateway_timeout_seconds,
            transport=transport,
            abandon_after=abandon_after,
        ),
    }
