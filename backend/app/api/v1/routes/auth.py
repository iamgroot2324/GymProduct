"""Authentication endpoints shared by the web and mobile clients.

Token transport is chosen per client (header `X-Client-Type`):

* web (default) - the refresh token is set as an HttpOnly, SameSite cookie scoped to
  `/api/v1/auth`, so page JavaScript can never read it. The access token is returned in
  the body and should be kept in memory only.
* mobile - both tokens are returned in the body; store the refresh token in the device's
  secure keystore (expo-secure-store).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Body, Request, Response, status
from fastapi.responses import JSONResponse

from app.api.deps import (
    ClientTypeDep,
    CurrentAuth,
    DbSession,
    RateLimiterDep,
    RequestMetaDep,
    SettingsDep,
)
from app.api.presenters import membership_out, token_response
from app.core.config import Settings
from app.core.errors import AppError, AuthenticationError, app_error_response
from app.db.base import utcnow
from app.models import ClientType, User
from app.schemas.auth import (
    LoginRequest,
    MeResponse,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
)
from app.schemas.common import error_responses
from app.schemas.onboarding import OrganizationOut
from app.services import auth as auth_service
from app.services.auth import IssuedTokens
from app.services.gyms import list_user_memberships
from app.services.onboarding import get_owned_organization

router = APIRouter(prefix="/auth", tags=["Authentication"])


def set_refresh_cookie(
    response: Response, token: str, expires_at: datetime, settings: Settings
) -> None:
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=token,
        max_age=max(0, int((expires_at - utcnow()).total_seconds())),
        path=settings.refresh_cookie_path,
        domain=settings.refresh_cookie_domain,
        secure=settings.refresh_cookie_secure,
        httponly=True,
        samesite=settings.refresh_cookie_samesite,
    )


def clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        path=settings.refresh_cookie_path,
        domain=settings.refresh_cookie_domain,
        secure=settings.refresh_cookie_secure,
        httponly=True,
        samesite=settings.refresh_cookie_samesite,
    )


def _issue_tokens(
    response: Response,
    user: User,
    tokens: IssuedTokens,
    client_type: ClientType,
    settings: Settings,
) -> TokenResponse:
    response.headers["Cache-Control"] = "no-store"
    web = client_type is ClientType.WEB
    if web:
        set_refresh_cookie(
            response, tokens.refresh_token, tokens.refresh_token_expires_at, settings
        )
    return token_response(user, tokens, now=utcnow(), include_refresh_token=not web)


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=TokenResponse,
    responses=error_responses(409, 422, 429),
    summary="Create an account and sign in",
)
async def register(
    payload: RegisterRequest,
    response: Response,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
    client_type: ClientTypeDep,
) -> TokenResponse:
    await limiter.hit("register", meta.ip_address, settings.rate_limit("register"))
    user, tokens = await auth_service.register_user(
        db,
        full_name=payload.full_name,
        email=payload.email,
        password=payload.password,
        client_type=client_type,
        meta=meta,
        settings=settings,
    )
    return _issue_tokens(response, user, tokens, client_type, settings)


@router.post(
    "/login",
    response_model=TokenResponse,
    responses=error_responses(401, 403, 422, 429),
    summary="Sign in with email and password",
)
async def login(
    payload: LoginRequest,
    response: Response,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
    client_type: ClientTypeDep,
) -> TokenResponse:
    # Per-IP limits slow down credential stuffing; per-email limits slow down
    # targeted guessing against a single account from many IPs.
    await limiter.hit("login-ip", meta.ip_address, settings.rate_limit("login_ip"))
    await limiter.hit("login-email", payload.email, settings.rate_limit("login_email"))
    user, tokens = await auth_service.login(
        db,
        email=payload.email,
        password=payload.password,
        client_type=client_type,
        meta=meta,
        settings=settings,
    )
    return _issue_tokens(response, user, tokens, client_type, settings)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    responses=error_responses(401, 422, 429),
    summary="Exchange a refresh token for a new token pair (rotation)",
)
async def refresh(
    request: Request,
    response: Response,
    db: DbSession,
    settings: SettingsDep,
    limiter: RateLimiterDep,
    meta: RequestMetaDep,
    payload: Annotated[RefreshRequest | None, Body()] = None,
) -> TokenResponse | JSONResponse:
    await limiter.hit("refresh", meta.ip_address, settings.rate_limit("refresh"))
    body_token = payload.refresh_token if payload else None
    raw_token = body_token or request.cookies.get(settings.refresh_cookie_name)
    if not raw_token:
        raise AuthenticationError("No refresh token was provided.", code="refresh_token_missing")
    from_cookie = body_token is None
    try:
        user, tokens = await auth_service.refresh_tokens(
            db, raw_refresh_token=raw_token, meta=meta, settings=settings
        )
    except AppError as exc:
        if not from_cookie:
            raise
        # Drop a dead cookie so the browser stops sending it.
        error = app_error_response(request, exc)
        clear_refresh_cookie(error, settings)
        return error
    client_type = ClientType.WEB if from_cookie else ClientType.MOBILE
    return _issue_tokens(response, user, tokens, client_type, settings)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401),
    summary="Sign out this session (revokes its access and refresh tokens)",
)
async def logout(
    auth: CurrentAuth, db: DbSession, settings: SettingsDep, meta: RequestMetaDep
) -> Response:
    await auth_service.logout(db, user=auth.user, auth_session=auth.session, meta=meta)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_refresh_cookie(response, settings)
    return response


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401),
    summary="Sign out every session of the current user (all devices)",
)
async def logout_all(
    auth: CurrentAuth, db: DbSession, settings: SettingsDep, meta: RequestMetaDep
) -> Response:
    await auth_service.logout_all(db, user=auth.user, meta=meta)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_refresh_cookie(response, settings)
    return response


@router.get(
    "/me",
    response_model=MeResponse,
    responses=error_responses(401),
    summary="Current user, gym memberships (with permissions) and owned organization",
)
async def me(auth: CurrentAuth, db: DbSession) -> MeResponse:
    memberships = await list_user_memberships(db, user_id=auth.user.id)
    organization = await get_owned_organization(db, user=auth.user)
    return MeResponse(
        user=UserOut.model_validate(auth.user),
        memberships=[membership_out(m, g) for m, g in memberships],
        organization=OrganizationOut.model_validate(organization) if organization else None,
    )
