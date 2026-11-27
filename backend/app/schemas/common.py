"""Shared schema building blocks: base classes, reusable field types, errors, pagination."""

from __future__ import annotations

import unicodedata
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
)


class RequestSchema(BaseModel):
    """Base for request bodies: unknown fields are rejected rather than silently ignored."""

    model_config = ConfigDict(extra="forbid")


class ResponseSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Reusable field types ------------------------------------------------------------


def _strip(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


def _clean_text(value: str) -> str:
    """Collapse whitespace runs (tabs/newlines become single spaces), then reject any
    remaining control characters such as NUL or BEL."""
    collapsed = " ".join(value.split())
    if any(unicodedata.category(ch) == "Cc" for ch in collapsed):
        raise ValueError("must not contain control characters")
    return collapsed


def _lower(value: str) -> str:
    return value.lower()


def _upper(value: Any) -> Any:
    return value.strip().upper() if isinstance(value, str) else value


EmailAddress = Annotated[EmailStr, BeforeValidator(_strip), AfterValidator(_lower)]

PersonName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
    AfterValidator(_clean_text),
]


# Trimmed, single-line text fields with length bounds.
Text20 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=20),
    AfterValidator(_clean_text),
]
Text100 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
    AfterValidator(_clean_text),
]
Text200 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_clean_text),
]
EntityName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=150),
    AfterValidator(_clean_text),
]

UpperAlpha3 = Annotated[str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z]{3}$")]
UpperAlpha2 = Annotated[str, BeforeValidator(_upper), StringConstraints(pattern=r"^[A-Z]{2}$")]


# --- Errors (documented in OpenAPI; produced by app.core.errors) ---------------------


class ErrorDetail(BaseModel):
    field: str | None = Field(description="Dotted path of the invalid field, if any.")
    message: str
    type: str | None = None


class ErrorBody(BaseModel):
    code: str = Field(description="Stable machine-readable error code.")
    message: str = Field(description="Human-readable message, safe to display.")
    details: list[ErrorDetail] | None = None
    request_id: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody


def error_responses(*status_codes: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI `responses=` helper documenting the shared error body."""
    return {code: {"model": ErrorResponse} for code in status_codes}


# --- Pagination -------------------------------------------------------------------------


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int
