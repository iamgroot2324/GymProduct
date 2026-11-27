from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.core.rate_limit import RateLimitRule
from app.schemas.auth import RegisterRequest
from app.schemas.gym import GymCreate, GymUpdate
from tests.settings import make_settings

# --- Settings guard rails ---------------------------------------------------------------


def test_test_settings_are_valid() -> None:
    settings = make_settings()
    assert settings.refresh_cookie_path == "/api/v1/auth"


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"jwt_secret_key": "too-short"}, "at least 32 characters"),
        ({"cors_origins": ["*"]}, "explicit origins"),
        (
            {"refresh_cookie_samesite": "none", "refresh_cookie_secure": False},
            "requires REFRESH_COOKIE_SECURE",
        ),
        ({"database_url": "postgresql://u:p@h/db_test"}, "asyncpg"),
        ({"rate_limit_login_ip": "lots"}, "Invalid rate limit"),
        (
            {
                "environment": "production",
                "jwt_secret_key": "change-me-" + "x" * 40,
                "refresh_cookie_secure": True,
            },
            "placeholder",
        ),
        (
            {"environment": "production", "refresh_cookie_secure": False},
            "must be true in production",
        ),
    ],
)
def test_insecure_settings_are_rejected(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        make_settings(**overrides)


def test_cors_origins_accept_comma_separated_values() -> None:
    settings = make_settings(cors_origins="http://a.example, http://b.example/")
    assert settings.cors_origins == ["http://a.example", "http://b.example"]


# --- Rate limit rules ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "limit", "window"),
    [
        ("10/minute", 10, 60),
        ("5/15minutes", 5, 900),
        ("100/hour", 100, 3600),
        ("3/30s", 3, 30),
        ("1/day", 1, 86400),
    ],
)
def test_rate_limit_rule_parsing(value: str, limit: int, window: int) -> None:
    assert RateLimitRule.parse(value) == RateLimitRule(limit, window)


@pytest.mark.parametrize("value", ["", "ten/minute", "10", "10/fortnight", "0/minute", "10/ms"])
def test_rate_limit_rule_rejects_invalid_values(value: str) -> None:
    with pytest.raises(ValueError, match="rate limit"):
        RateLimitRule.parse(value)


# --- Request schemas ------------------------------------------------------------------------


def test_registration_normalises_input() -> None:
    request = RegisterRequest(
        full_name="  Ana \t Silva ", email=" Ana@Example.COM ", password="Passw0rd-long"
    )
    assert (request.full_name, request.email) == ("Ana Silva", "ana@example.com")


@pytest.mark.parametrize("name", ["", "   ", "Bad\x00Name", "x" * 121])
def test_registration_rejects_bad_names(name: str) -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(full_name=name, email="a@example.com", password="Passw0rd-long")


@pytest.mark.parametrize("password", ["Sh0rt", "no-digits-here", "1234567890", " " * 12, "a1" * 65])
def test_registration_rejects_weak_passwords(password: str) -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(full_name="Ana", email="a@example.com", password=password)


def test_gym_create_validates_codes_and_timezone() -> None:
    gym = GymCreate(name="Core Gym", currency="usd", country_code="us", timezone="America/New_York")
    assert (gym.currency, gym.country_code) == ("USD", "US")
    for bad in (
        {"currency": "US"},
        {"currency": "USD", "timezone": "Not/AZone"},
        {"currency": "USD", "country_code": "USA"},
    ):
        with pytest.raises(ValidationError):
            GymCreate(name="Core Gym", **bad)


def test_gym_update_rejects_empty_and_null_required_fields() -> None:
    with pytest.raises(ValidationError, match="at least one field"):
        GymUpdate()
    with pytest.raises(ValidationError, match="cannot be null"):
        GymUpdate(currency=None)
    assert GymUpdate(phone=None).model_fields_set == {"phone"}  # optional fields may be cleared
