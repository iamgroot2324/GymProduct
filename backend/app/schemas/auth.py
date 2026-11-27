from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field

from app.schemas.common import EmailAddress, PersonName, RequestSchema, ResponseSchema
from app.schemas.gym import MembershipOut
from app.schemas.onboarding import OrganizationOut

PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128  # bounded to keep hashing cost predictable


def _check_password_strength(value: str) -> str:
    if not value.strip():
        raise ValueError("Password cannot be blank.")
    if not any(ch.isalpha() for ch in value) or not any(ch.isdigit() for ch in value):
        raise ValueError("Password must contain at least one letter and one number.")
    return value


NewPassword = Annotated[
    str,
    Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH),
    AfterValidator(_check_password_strength),
]


class RegisterRequest(RequestSchema):
    full_name: PersonName
    email: EmailAddress
    password: NewPassword


class LoginRequest(RequestSchema):
    email: EmailAddress
    # No strength rules on login: just bound the size of what we hash.
    password: Annotated[str, Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)]


class RefreshRequest(RequestSchema):
    """Mobile clients send the refresh token in the body; web clients send nothing and
    rely on the HttpOnly cookie."""

    refresh_token: Annotated[str, Field(min_length=20, max_length=256)] | None = None


class UserOut(ResponseSchema):
    id: uuid.UUID
    email: str
    full_name: str
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None


class TokenResponse(BaseModel):
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - OAuth 2.0 token type, not a secret
    access_token: str
    expires_in: int = Field(description="Access token lifetime in seconds.")
    access_token_expires_at: datetime
    refresh_token: str | None = Field(
        default=None,
        description="Only returned to mobile clients (X-Client-Type: mobile). "
        "Web clients receive it as an HttpOnly cookie instead.",
    )
    refresh_token_expires_at: datetime
    user: UserOut


class MeResponse(BaseModel):
    user: UserOut
    memberships: list[MembershipOut]
    organization: OrganizationOut | None = Field(
        description="The organization this user owns, if they have completed onboarding."
    )
