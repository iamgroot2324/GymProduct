from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.core.rbac import GymRole
from app.models.invitation import InvitationStatus
from app.schemas.common import EmailAddress, RequestSchema
from app.schemas.gym import GymSummary, MembershipOut
from app.schemas.staff import StaffAssignableRole


class InvitationCreateRequest(RequestSchema):
    email: EmailAddress
    role: StaffAssignableRole


class InviterOut(BaseModel):
    id: uuid.UUID
    full_name: str


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: GymRole
    status: InvitationStatus = Field(
        description="Effective status (pending past expiry = expired)."
    )
    expires_at: datetime
    created_at: datetime
    invited_by: InviterOut | None
    accepted_at: datetime | None
    revoked_at: datetime | None


class InvitationCreatedResponse(BaseModel):
    invitation: InvitationOut
    invite_url: str = Field(
        description="Acceptance link containing the secret token. Returned only once, at "
        "creation; share it with the invitee if email delivery is disabled."
    )
    email_delivery: Literal["queued", "disabled"]


InvitationToken = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=20, max_length=256)
]


class InvitationTokenRequest(RequestSchema):
    token: InvitationToken


class InvitationPreviewResponse(BaseModel):
    gym: GymSummary
    email: str
    role: GymRole
    status: InvitationStatus
    expires_at: datetime
    invited_by_name: str | None


class InvitationAcceptResponse(BaseModel):
    membership: MembershipOut
