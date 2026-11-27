from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import AuditReader, DbSession, PaginationDep
from app.api.presenters import audit_log_out
from app.schemas.audit import AuditLogOut
from app.schemas.common import Page, error_responses
from app.services.audit import list_gym_audit_logs

router = APIRouter(prefix="/gyms/{gym_id}/audit-logs", tags=["Audit"])


@router.get(
    "",
    response_model=Page[AuditLogOut],
    responses=error_responses(401, 403, 404),
    summary="Security and administration events for the gym, newest first (owner, manager)",
)
async def list_audit_logs(
    ctx: AuditReader, db: DbSession, page: PaginationDep
) -> Page[AuditLogOut]:
    rows, total = await list_gym_audit_logs(
        db, gym_id=ctx.gym.id, limit=page.limit, offset=page.offset
    )
    return Page[AuditLogOut](
        items=[audit_log_out(entry, actor) for entry, actor in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )
