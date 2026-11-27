"""Application error types and the handlers that render them as a consistent JSON body.

Every error response has the shape::

    {
      "error": {
        "code": "machine_readable_code",
        "message": "Human readable explanation.",
        "details": [{"field": "email", "message": "...", "type": "value_error"}] | null,
        "request_id": "..."
      }
    }

Clients branch on `error.code`; `message` is safe to show to end users.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

_BEARER_CHALLENGE = 'Bearer realm="gymnexus"'


class AppError(Exception):
    """Base class for expected, client-facing errors."""

    status_code: int = 400
    code: str = "bad_request"
    default_message: str = "The request could not be processed."

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.message = message or self.default_message
        if code is not None:
            self.code = code
        self.details = details
        self.headers = headers
        super().__init__(self.message)


class AuthenticationError(AppError):
    status_code = 401
    code = "not_authenticated"
    default_message = "Authentication is required to access this resource."

    def __init__(self, message: str | None = None, **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        challenge = f'{_BEARER_CHALLENGE}, error="invalid_token"'
        if self.code == "not_authenticated":
            challenge = _BEARER_CHALLENGE
        self.headers = {"WWW-Authenticate": challenge, **(self.headers or {})}


class InvalidCredentialsError(AuthenticationError):
    code = "invalid_credentials"
    default_message = "Invalid email or password."


class InvalidTokenError(AuthenticationError):
    code = "invalid_token"
    default_message = "The access token is invalid."


class TokenExpiredError(AuthenticationError):
    code = "token_expired"
    default_message = "The access token has expired."


class SessionRevokedError(AuthenticationError):
    code = "session_revoked"
    default_message = "This session has been signed out. Please sign in again."


class PermissionDeniedError(AppError):
    status_code = 403
    code = "permission_denied"
    default_message = "You do not have permission to perform this action."


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"
    default_message = "The requested resource was not found."


class ConflictError(AppError):
    status_code = 409
    code = "conflict"
    default_message = "The request conflicts with the current state of the resource."


class GoneError(AppError):
    status_code = 410
    code = "gone"
    default_message = "The requested resource is no longer available."


class UnprocessableError(AppError):
    """Input that passed schema validation but breaks a business rule (e.g. a future
    joining date, a duration too long for its unit)."""

    status_code = 422
    code = "unprocessable"
    default_message = "The request contains invalid data."


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"
    default_message = "Too many requests. Please wait before trying again."


_STATUS_CODES = {
    400: "bad_request",
    401: "not_authenticated",
    403: "permission_denied",
    404: "not_found",
    405: "method_not_allowed",
    406: "not_acceptable",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    429: "rate_limited",
}


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def error_response(
    request: Request,
    *,
    status_code: int,
    code: str,
    message: str,
    details: Sequence[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body = {
        "error": {
            "code": code,
            "message": message,
            "details": list(details) if details else None,
            "request_id": _request_id(request),
        }
    }
    return JSONResponse(status_code=status_code, content=body, headers=headers)


def app_error_response(request: Request, exc: AppError) -> JSONResponse:
    return error_response(
        request,
        status_code=exc.status_code,
        code=exc.code,
        message=exc.message,
        details=exc.details,
        headers=exc.headers,
    )


def _format_validation_errors(errors: Sequence[Any]) -> list[dict[str, Any]]:
    """Convert Pydantic errors into `{field, message, type}` without echoing input values."""
    formatted: list[dict[str, Any]] = []
    for error in errors:
        loc = [str(part) for part in error.get("loc", ())]
        if loc and loc[0] == "body":
            loc = loc[1:]
        message = str(error.get("msg", "Invalid value."))
        if message.startswith("Value error, "):
            message = message.removeprefix("Value error, ")
        if error.get("type") == "json_invalid":
            message = "The request body is not valid JSON."
        formatted.append(
            {"field": ".".join(loc) or None, "message": message, "type": error.get("type")}
        )
    return formatted


async def _handle_app_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)  # noqa: S101 - registered for AppError only
    return app_error_response(request, exc)


async def _handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101
    return error_response(
        request,
        status_code=422,
        code="validation_error",
        message="The request contains invalid data.",
        details=_format_validation_errors(exc.errors()),
    )


async def _handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101
    code = _STATUS_CODES.get(exc.status_code, "http_error")
    message = exc.detail if isinstance(exc.detail, str) else "The request could not be processed."
    if exc.status_code == 404 and message == "Not Found":
        message = "The requested resource was not found."
    return error_response(
        request,
        status_code=exc.status_code,
        code=code,
        message=message,
        headers=dict(exc.headers) if exc.headers else None,
    )


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error while processing %s %s", request.method, request.url.path)
    return error_response(
        request,
        status_code=500,
        code="internal_error",
        message="An unexpected error occurred. Please try again later.",
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(Exception, _handle_unexpected_error)
