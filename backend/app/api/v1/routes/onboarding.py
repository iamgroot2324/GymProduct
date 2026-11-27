from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import CurrentAuth, DbSession, RequestMetaDep
from app.api.presenters import membership_out
from app.schemas.common import error_responses
from app.schemas.gym import GymOut
from app.schemas.onboarding import OnboardingRequest, OnboardingResponse, OrganizationOut
from app.services.onboarding import onboard_owner

router = APIRouter(prefix="/onboarding", tags=["Onboarding"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=OnboardingResponse,
    responses=error_responses(401, 409, 422),
    summary="Create your organization and first gym; you become its owner",
)
async def onboard(
    payload: OnboardingRequest, auth: CurrentAuth, db: DbSession, meta: RequestMetaDep
) -> OnboardingResponse:
    organization, gym, membership = await onboard_owner(
        db,
        user=auth.user,
        organization_name=payload.organization_name,
        gym_data=payload.gym,
        meta=meta,
    )
    return OnboardingResponse(
        organization=OrganizationOut.model_validate(organization),
        gym=GymOut.model_validate(gym),
        membership=membership_out(membership, gym),
    )
