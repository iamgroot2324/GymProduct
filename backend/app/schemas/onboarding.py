from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.schemas.common import EntityName, RequestSchema, ResponseSchema
from app.schemas.gym import GymCreate, GymOut, MembershipOut


class OrganizationOut(ResponseSchema):
    id: uuid.UUID
    name: str
    owner_user_id: uuid.UUID
    created_at: datetime


class OnboardingRequest(RequestSchema):
    organization_name: EntityName
    gym: GymCreate


class OnboardingResponse(BaseModel):
    organization: OrganizationOut
    gym: GymOut
    membership: MembershipOut
