from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Query, Response, UploadFile, status
from fastapi.responses import RedirectResponse

from app.api.deps import (
    DbSession,
    GatewaysDep,
    PaginationDep,
    PaymentsReader,
    PaymentsRecorder,
    PaymentsRefunder,
    PaymentsVerifier,
    RequestMetaDep,
    SettingsDep,
)
from app.api.presenters import payment_detail_out, payment_out
from app.core.errors import ConflictError
from app.models import PaymentMethod, PaymentRecordStatus
from app.schemas.common import Page, error_responses
from app.schemas.finance import PaymentDetailOut, PaymentOut, ReasonRequest, RefundCreate, VerifyOut
from app.services import online_payments, payments, pdf
from app.services.payments import MAX_PROOF_BYTES, PaymentListQuery
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}/payments", tags=["Payments"])
public_router = APIRouter(prefix="/payments", tags=["Payment gateway returns"])


async def _detail(db: DbSession, ctx: GymContext, payment_id: uuid.UUID) -> PaymentDetailOut:
    return payment_detail_out(*await payments.payment_detail(db, ctx=ctx, payment_id=payment_id))


@router.get(
    "",
    response_model=Page[PaymentOut],
    responses=error_responses(401, 403, 404, 422),
    summary="Payments with search and filters",
)
async def list_payments(
    ctx: PaymentsReader,
    db: DbSession,
    page: PaginationDep,
    status_filter: Annotated[PaymentRecordStatus | None, Query(alias="status")] = None,
    method: PaymentMethod | None = None,
    member_id: uuid.UUID | None = None,
    invoice_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> Page[PaymentOut]:
    rows, total = await payments.list_payments(
        db,
        ctx=ctx,
        query=PaymentListQuery(
            status=status_filter,
            method=method,
            member_id=member_id,
            invoice_id=invoice_id,
            q=q,
            date_from=date_from,
            date_to=date_to,
            limit=page.limit,
            offset=page.offset,
        ),
    )
    return Page[PaymentOut](
        items=[payment_out(p, m, i) for p, m, i in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get(
    "/{payment_id}", response_model=PaymentDetailOut, responses=error_responses(401, 403, 404)
)
async def get_payment(
    payment_id: uuid.UUID, ctx: PaymentsReader, db: DbSession
) -> PaymentDetailOut:
    return await _detail(db, ctx, payment_id)


@router.post(
    "/{payment_id}/approve",
    response_model=PaymentDetailOut,
    responses=error_responses(401, 403, 404, 409),
    summary="Approve a pending bank transfer",
)
async def approve(
    payment_id: uuid.UUID, ctx: PaymentsVerifier, db: DbSession, meta: RequestMetaDep
) -> PaymentDetailOut:
    await payments.approve_bank_transfer(db, ctx=ctx, payment_id=payment_id, meta=meta)
    return await _detail(db, ctx, payment_id)


@router.post(
    "/{payment_id}/reject",
    response_model=PaymentDetailOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Reject a pending bank transfer",
)
async def reject(
    payment_id: uuid.UUID,
    payload: ReasonRequest,
    ctx: PaymentsVerifier,
    db: DbSession,
    meta: RequestMetaDep,
) -> PaymentDetailOut:
    await payments.reject_bank_transfer(
        db, ctx=ctx, payment_id=payment_id, reason=payload.reason, meta=meta
    )
    return await _detail(db, ctx, payment_id)


@router.post(
    "/{payment_id}/cancel",
    response_model=PaymentDetailOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Withdraw a pending offline payment entered in error",
)
async def cancel(
    payment_id: uuid.UUID,
    payload: ReasonRequest,
    ctx: PaymentsRecorder,
    db: DbSession,
    meta: RequestMetaDep,
) -> PaymentDetailOut:
    await payments.cancel_pending_payment(
        db, ctx=ctx, payment_id=payment_id, reason=payload.reason, meta=meta
    )
    return await _detail(db, ctx, payment_id)


@router.post(
    "/{payment_id}/refunds",
    status_code=status.HTTP_201_CREATED,
    response_model=PaymentDetailOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Record a full or partial refund (do eSewa/Khalti refunds in their dashboards)",
)
async def refund(
    payment_id: uuid.UUID,
    payload: RefundCreate,
    ctx: PaymentsRefunder,
    db: DbSession,
    meta: RequestMetaDep,
) -> PaymentDetailOut:
    await payments.refund_payment(
        db,
        ctx=ctx,
        payment_id=payment_id,
        amount=payload.amount,
        reason=payload.reason,
        reference=payload.reference,
        meta=meta,
    )
    return await _detail(db, ctx, payment_id)


@router.post(
    "/{payment_id}/verify",
    response_model=VerifyOut,
    responses=error_responses(401, 403, 404, 409),
    summary="Re-check an online payment with its provider",
)
async def verify(
    payment_id: uuid.UUID, ctx: PaymentsRecorder, db: DbSession, gateways: GatewaysDep
) -> VerifyOut:
    _, outcome = await online_payments.verify_by_staff(
        db, ctx=ctx, payment_id=payment_id, gateways=gateways
    )
    detail = await _detail(db, ctx, payment_id)
    return VerifyOut(payment=detail, outcome=outcome)


@router.put(
    "/{payment_id}/proof",
    response_model=PaymentDetailOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Attach proof of a bank transfer (image or PDF, max 5 MB)",
)
async def upload_proof(
    payment_id: uuid.UUID,
    file: UploadFile,
    ctx: PaymentsRecorder,
    db: DbSession,
    meta: RequestMetaDep,
) -> PaymentDetailOut:
    data = await file.read(MAX_PROOF_BYTES + 1)
    await payments.upload_proof(db, ctx=ctx, payment_id=payment_id, data=data, meta=meta)
    return await _detail(db, ctx, payment_id)


@router.get(
    "/{payment_id}/proof", response_class=Response, responses=error_responses(401, 403, 404)
)
async def get_proof(payment_id: uuid.UUID, ctx: PaymentsReader, db: DbSession) -> Response:
    proof = await payments.get_proof(db, ctx=ctx, payment_id=payment_id)
    return Response(
        content=proof.data,
        media_type=proof.content_type,
        headers={"Cache-Control": "private, no-store", "Content-Disposition": "inline"},
    )


@router.get(
    "/{payment_id}/receipt.pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}, **error_responses(401, 403, 404, 409)},
    summary="Receipt for a completed payment",
)
async def receipt(
    payment_id: uuid.UUID, ctx: PaymentsReader, db: DbSession, download: bool = False
) -> Response:
    payment, _member, invoice, refunds = await payments.payment_detail(
        db, ctx=ctx, payment_id=payment_id
    )
    if payment.receipt_number is None:
        raise ConflictError("Receipts exist only for completed payments.", code="no_receipt")
    content = pdf.receipt_pdf(payment, invoice, refunds, timezone=ctx.gym.timezone)
    disposition = "attachment" if download else "inline"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{disposition}; filename="{payment.receipt_number}.pdf"',
            "Cache-Control": "private, no-store",
        },
    )


# --- Gateway return URLs (public: the payer's browser lands here) -------------------------


def _back_to_app(
    settings: SettingsDep, payment_id: uuid.UUID | None, outcome: str
) -> RedirectResponse:
    query = {"outcome": outcome, **({"payment": str(payment_id)} if payment_id else {})}
    return RedirectResponse(
        f"{settings.web_app_url}/payments/result?{urlencode(query)}", status_code=303
    )


@public_router.get(
    "/esewa/return",
    include_in_schema=True,
    summary="eSewa success/failure redirect (verified server-side)",
)
async def esewa_return(
    db: DbSession,
    settings: SettingsDep,
    gateways: GatewaysDep,
    data: Annotated[str | None, Query(max_length=4000)] = None,
    ref: Annotated[str | None, Query(max_length=100)] = None,
) -> RedirectResponse:
    result = await online_payments.handle_esewa_return(db, data=data, ref=ref, gateways=gateways)
    return _back_to_app(settings, result.payment_id, result.outcome)


@public_router.get(
    "/khalti/return", summary="Khalti redirect (verified server-side with the lookup API)"
)
async def khalti_return(
    db: DbSession,
    settings: SettingsDep,
    gateways: GatewaysDep,
    pidx: Annotated[str | None, Query(max_length=100)] = None,
) -> RedirectResponse:
    result = await online_payments.handle_khalti_return(db, pidx=pidx, gateways=gateways)
    return _back_to_app(settings, result.payment_id, result.outcome)
