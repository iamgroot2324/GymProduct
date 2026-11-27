from __future__ import annotations

from httpx import AsyncClient

from tests.integration.conftest import ApiFactory
from tests.integration.helpers import API


async def test_liveness(client: AsyncClient) -> None:
    response = await client.get(f"{API}/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_readiness_reports_dependencies(client: AsyncClient) -> None:
    response = await client.get(f"{API}/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok", "redis": "ok"}}


async def test_readiness_returns_503_when_redis_is_unreachable(make_api: ApiFactory) -> None:
    _, client = await make_api(redis_url="redis://127.0.0.1:6390/0")  # nothing listens here
    response = await client.get(f"{API}/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["checks"] == {"database": "ok", "redis": "error"}


async def test_unknown_route_uses_standard_error_body(client: AsyncClient) -> None:
    response = await client.get(f"{API}/does-not-exist")
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["request_id"] == response.headers["X-Request-ID"]


async def test_security_headers_and_request_id(client: AsyncClient) -> None:
    response = await client.get(f"{API}/health", headers={"X-Request-ID": "trace-123"})
    assert response.headers["X-Request-ID"] == "trace-123"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Cache-Control"] == "no-store"

    # Malformed incoming ids are replaced rather than reflected.
    response = await client.get(f"{API}/health", headers={"X-Request-ID": "bad id\x7f!"})
    assert response.headers["X-Request-ID"] != "bad id\x7f!"


async def test_cors_allows_configured_origin_with_credentials(client: AsyncClient) -> None:
    preflight = {
        "Origin": "http://localhost:3000",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,authorization",
    }
    response = await client.options(f"{API}/auth/login", headers=preflight)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert response.headers["access-control-allow-credentials"] == "true"


async def test_cors_rejects_unknown_origin(client: AsyncClient) -> None:
    preflight = {"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}
    response = await client.options(f"{API}/auth/login", headers=preflight)
    assert "access-control-allow-origin" not in response.headers
