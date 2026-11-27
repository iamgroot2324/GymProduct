"""Brute-force protection on authentication endpoints."""

from __future__ import annotations

import pytest

from tests.integration.conftest import ApiFactory
from tests.integration.helpers import API, PASSWORD, error_code, login, register


@pytest.fixture(autouse=True)
def frozen_rate_limit_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """The limiter uses fixed windows; freeze its clock mid-window so a test never
    straddles a window boundary (which made these tests flaky)."""
    monkeypatch.setattr("app.core.rate_limit._now", lambda: 1_800_000_030.0)


async def test_login_is_rate_limited_per_ip(make_api: ApiFactory) -> None:
    _, client = await make_api(
        rate_limit_enabled=True, rate_limit_login_ip="3/minute", rate_limit_login_email="100/minute"
    )
    for attempt in range(3):
        response = await login(
            client, email=f"guess{attempt}@example.com", password="Wrong-passw0rd"
        )
        assert response.status_code == 401
    blocked = await login(client, email="guess9@example.com", password="Wrong-passw0rd")
    assert blocked.status_code == 429
    assert error_code(blocked) == "rate_limited"
    assert 1 <= int(blocked.headers["retry-after"]) <= 60


async def test_login_is_rate_limited_per_account(make_api: ApiFactory) -> None:
    _, client = await make_api(
        rate_limit_enabled=True,
        rate_limit_login_ip="100/minute",
        rate_limit_login_email="2/15minutes",
    )
    await register(client, email="target@example.com")
    for _ in range(2):
        assert (
            await login(client, email="target@example.com", password="Wrong-passw0rd")
        ).status_code == 401
    # Even the right password is refused while the account is throttled...
    assert (await login(client, email="TARGET@example.com", password=PASSWORD)).status_code == 429
    # ...but other accounts are unaffected.
    assert (await login(client, email="other@example.com", password=PASSWORD)).status_code == 401


async def test_registration_is_rate_limited(make_api: ApiFactory) -> None:
    _, client = await make_api(rate_limit_enabled=True, rate_limit_register="2/hour")
    await register(client, email="one@example.com")
    await register(client, email="two@example.com")
    response = await client.post(
        f"{API}/auth/register",
        json={"full_name": "Three", "email": "three@example.com", "password": PASSWORD},
    )
    assert response.status_code == 429


async def test_rate_limiter_fails_open_when_redis_is_down(make_api: ApiFactory) -> None:
    _, client = await make_api(
        rate_limit_enabled=True,
        rate_limit_login_ip="1/minute",
        redis_url="redis://127.0.0.1:6390/0",
    )
    response = await login(client, email="nobody@example.com", password="Wrong-passw0rd")
    assert response.status_code == 401  # authentication still works without Redis
