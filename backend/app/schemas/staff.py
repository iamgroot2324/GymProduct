from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, model_validator

from app.core.rbac import GymRole
from app.models.membership import MembershipStatus
from app.schemas.common import RequestSchema, ResponseSchema

# Roles that can be granted through staff endpoints (never "owner" or "member").
StaffAssignableRole = Literal["manager", "receptionist", "trainer"]


class StaffUser(ResponseSchema):
    id: uuid.UUID
    full_name: str
    email: str


class StaffMemberOut(BaseModel):
    id: uuid.UUID
    user: StaffUser
    role: GymRole
    status: MembershipStatus
    invited_by_user_id: uuid.UUID | None
    joined_at: datetime


class StaffUpdateRequest(RequestSchema):
    role: StaffAssignableRole | None = None
    status: Literal["active", "suspended"] | None = None

    @model_validator(mode="after")
    def _at_least_one_change(self) -> StaffUpdateRequest:
        if self.role is None and self.status is None:
            raise ValueError("Provide a new role and/or status.")
        return self
