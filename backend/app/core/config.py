"""Application settings, loaded from environment variables and optional `.env` files.

Real environment variables always take precedence over `.env` files. Secrets have no
defaults: the API refuses to start without `DATABASE_URL` and `JWT_SECRET_KEY`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.rate_limit import RateLimitRule

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent

# Repository-root `.env` is the documented location; `backend/.env` is also honoured.
_ENV_FILES = (REPO_ROOT / ".env", BACKEND_DIR / ".env")

# Substrings that indicate a value was copied from `.env.example` without being changed.
_PLACEHOLDER_MARKERS = ("change-me", "changeme", "replace-me", "placeholder")

Environment = Literal["development", "test", "staging", "production"]


def _require_asyncpg_url(value: str | None) -> str | None:
    if value is not None and not value.startswith("postgresql+asyncpg://"):
        raise ValueError(
            "must be a PostgreSQL URL using the asyncpg driver (postgresql+asyncpg://...)"
        )
    return value


class Settings(BaseSettings):
    """Runtime configuration for the API."""

    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    # --- General ------------------------------------------------------------------
    environment: Environment = "development"
    app_name: str = "GymNexus AI"
    api_v1_prefix: str = "/api/v1"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    enable_api_docs: bool = True

    # --- Database -----------------------------------------------------------------
    database_url: str
    migration_database_url: str | None = None
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_echo: bool = False

    # --- Redis --------------------------------------------------------------------
    redis_url: str = "redis://localhost:6379/0"

    # --- Authentication -----------------------------------------------------------
    jwt_secret_key: SecretStr
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_issuer: str = "gymnexus-api"
    jwt_audience: str = "gymnexus-clients"
    jwt_leeway_seconds: int = Field(default=5, ge=0, le=60)
    access_token_ttl_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_ttl_days: int = Field(default=14, ge=1, le=90)
    session_absolute_ttl_days: int = Field(default=30, ge=1, le=365)

    refresh_cookie_name: str = "gymnexus_refresh"
    refresh_cookie_secure: bool = True
    refresh_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    refresh_cookie_domain: str | None = None

    # --- CORS & links -------------------------------------------------------------
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )
    web_app_url: str = "http://localhost:3000"
    invitation_ttl_hours: int = Field(default=72, ge=1, le=24 * 30)

    # --- Rate limiting (format "<count>/<period>", see RateLimitRule.parse) -------
    rate_limit_enabled: bool = True
    rate_limit_register: str = "10/hour"
    rate_limit_login_ip: str = "30/minute"
    rate_limit_login_email: str = "10/15minutes"
    rate_limit_refresh: str = "60/minute"
    rate_limit_invitation_lookup: str = "30/minute"
    rate_limit_invitation_create: str = "50/hour"
    # Attendance QR codes: issuing (per member account) and scanning (per staff account).
    rate_limit_qr_issue: str = "12/minute"
    rate_limit_qr_scan: str = "60/minute"

    # --- Outgoing email -----------------------------------------------------------
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    smtp_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    email_from: str = "GymNexus AI <no-reply@localhost>"

    # --- Online payment gateways (credentials only ever come from the environment) --------
    # Public base URL of this API, used for gateway return/callback URLs.
    public_api_url: str = "http://localhost:8000"
    gateway_timeout_seconds: float = Field(default=15.0, gt=0, le=60)
    # eSewa ePay v2 (https://developer.esewa.com.np/pages/Epay). Empty = disabled.
    esewa_environment: Literal["sandbox", "production"] = "sandbox"
    esewa_product_code: str | None = None
    esewa_secret_key: SecretStr | None = None
    # Khalti Web Checkout / KPG-2 (https://docs.khalti.com/khalti-epayment/). Empty = disabled.
    khalti_environment: Literal["sandbox", "production"] = "sandbox"
    khalti_secret_key: SecretStr | None = None
    # After this long, a checkout the provider has no record of (eSewa NOT_FOUND) is marked
    # failed. Before that it stays pending: the payer may still be on the provider's page.
    online_payment_timeout_minutes: int = Field(default=60, ge=5, le=1440)

    # --- Attendance (Milestone 4) ---------------------------------------------------------
    # Lifetime of a member's check-in QR code. Short, so a screenshot is useless quickly.
    attendance_qr_ttl_seconds: int = Field(default=45, ge=30, le=60)
    # A check-in still open after this many hours is closed automatically (marked
    # auto_closed, without inventing a check-out time) so it never blocks the next visit.
    attendance_auto_close_hours: int = Field(default=12, ge=1, le=48)

    # --- Validators -----------------------------------------------------------------
    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_cors_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip().rstrip("/") for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def _validate_database_urls(cls, value: str | None) -> str | None:
        return _require_asyncpg_url(value)

    @field_validator("web_app_url", "public_api_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @field_validator(
        "rate_limit_register",
        "rate_limit_qr_issue",
        "rate_limit_qr_scan",
        "rate_limit_login_ip",
        "rate_limit_login_email",
        "rate_limit_refresh",
        "rate_limit_invitation_lookup",
        "rate_limit_invitation_create",
    )
    @classmethod
    def _validate_rate_limit_rule(cls, value: str) -> str:
        RateLimitRule.parse(value)  # raises ValueError with a helpful message
        return value

    @model_validator(mode="after")
    def _check_security_invariants(self) -> Settings:
        secret = self.jwt_secret_key.get_secret_value()
        if len(secret) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters long.")
        if "*" in self.cors_origins:
            raise ValueError(
                "CORS_ORIGINS must list explicit origins; '*' is not allowed with credentials."
            )
        if self.refresh_cookie_samesite == "none" and not self.refresh_cookie_secure:
            raise ValueError("REFRESH_COOKIE_SAMESITE=none requires REFRESH_COOKIE_SECURE=true.")
        if self.environment == "production":
            if any(marker in secret.lower() for marker in _PLACEHOLDER_MARKERS):
                raise ValueError("JWT_SECRET_KEY still contains a placeholder value.")
            if not self.refresh_cookie_secure:
                raise ValueError("REFRESH_COOKIE_SECURE must be true in production.")
            if self.esewa_product_code == "EPAYTEST" and self.esewa_environment == "production":
                raise ValueError("ESEWA_PRODUCT_CODE=EPAYTEST is the public sandbox merchant.")
        return self

    # --- Convenience ----------------------------------------------------------------
    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def refresh_cookie_path(self) -> str:
        """The refresh cookie is only ever sent to the auth endpoints."""
        return f"{self.api_v1_prefix}/auth"

    def rate_limit(self, name: str) -> RateLimitRule:
        """Parsed rule for a `rate_limit_<name>` setting."""
        return RateLimitRule.parse(getattr(self, f"rate_limit_{name}"))


class MigrationSettings(BaseSettings):
    """Minimal settings for Alembic, so migrations don't require auth secrets."""

    model_config = SettingsConfigDict(
        env_file=_ENV_FILES, env_file_encoding="utf-8", env_ignore_empty=True, extra="ignore"
    )

    database_url: str | None = None
    migration_database_url: str | None = None

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def _validate_database_urls(cls, value: str | None) -> str | None:
        return _require_asyncpg_url(value)

    @property
    def effective_url(self) -> str:
        url = self.migration_database_url or self.database_url
        if not url:
            raise RuntimeError("Set MIGRATION_DATABASE_URL (or DATABASE_URL) to run migrations.")
        return url


@lru_cache
def get_settings() -> Settings:
    """Settings singleton for the running process (tests construct Settings directly)."""
    return Settings()  # required values (DATABASE_URL, JWT_SECRET_KEY) come from the environment
