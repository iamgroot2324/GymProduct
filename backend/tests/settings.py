"""Test configuration.

Integration tests run against real PostgreSQL and Redis (docker compose services),
because tenant isolation relies on PostgreSQL row-level security, constraints and
locking that an in-memory database cannot emulate.

Connection URLs, in order of precedence:
  TEST_DATABASE_URL            runtime role (no BYPASSRLS) used by the app under test
  TEST_MIGRATION_DATABASE_URL  schema owner, used for migrations and per-test cleanup
  TEST_REDIS_URL               default redis://127.0.0.1:6379/15
Without the TEST_* variables, URLs are derived from DATABASE_URL / MIGRATION_DATABASE_URL
in the repository `.env`, with the database name replaced by POSTGRES_TEST_DB
(default `gymnexus_test`). Tests TRUNCATE tables, so any database whose name does not end
in `_test` is refused.
"""

from __future__ import annotations

import os
from typing import Any

from sqlalchemy import make_url

from app.core.config import MigrationSettings, Settings

TEST_DB_NAME = os.environ.get("POSTGRES_TEST_DB", "gymnexus_test")
JWT_SECRET = "automated-test-secret-key-0123456789-abcdefghijklmnopqrstuvwxyz"


class InvalidTestConfiguration(RuntimeError):
    pass


def _test_database_url(explicit_var: str, base_url: str | None) -> str:
    url = os.environ.get(explicit_var)
    if not url:
        if not base_url:
            raise InvalidTestConfiguration(
                f"Set {explicit_var}, or configure DATABASE_URL and MIGRATION_DATABASE_URL in .env"
            )
        url = make_url(base_url).set(database=TEST_DB_NAME).render_as_string(hide_password=False)
    database = make_url(url).database or ""
    if not database.endswith("_test"):
        raise InvalidTestConfiguration(
            f"Refusing to run tests against database {database!r}: its name must end in '_test'."
        )
    return url


_base = MigrationSettings()
APP_DATABASE_URL = _test_database_url("TEST_DATABASE_URL", _base.database_url)
OWNER_DATABASE_URL = _test_database_url("TEST_MIGRATION_DATABASE_URL", _base.migration_database_url)
REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://127.0.0.1:6379/15")


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "test",
        "database_url": APP_DATABASE_URL,
        "migration_database_url": OWNER_DATABASE_URL,
        "redis_url": REDIS_URL,
        "jwt_secret_key": JWT_SECRET,
        "refresh_cookie_secure": False,
        "cors_origins": ["http://localhost:3000"],
        "web_app_url": "http://localhost:3000",
        "rate_limit_enabled": False,
        "smtp_host": None,
        "db_pool_size": 5,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)
