from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Header, Query, Response, status
from sqlalchemy import select

from app.api.deps import (
    DbSession,
    GatewaysDep,
    InvoicesManager,
    InvoicesReader,
    PaginationDep,
    PaymentsReader,
    PaymentsRecorder,
    RequestMetaDep,
    SettingsDep,
)
from app.api.presenters import invoice_out, payment_out
from app.models import InvoiceStatus, Member, Payment, PaymentMethod
from app.schemas.common import Page, error_responses
from app.schemas.finance import (
    CheckoutOut,
    IdempotencyKey,
    InvoiceOut,
    InvoiceUpdate,
    OnlineCheckoutOut,
    OnlinePaymentCreate,
    PaymentCreate,
    PaymentOut,
    ReasonRequest,
)
from app.services import invoicing, online_payments, payments, pdf
from app.services.members import gym_today
from app.services.tenancy import GymContext

router = APIRouter(prefix="/gyms/{gym_id}/invoices", tags=["Invoices"])
IdempotencyHeader = Annotated[IdempotencyKey | None, Header(alias="Idempotency-Key")]


async def _present(db: DbSession, ctx: GymContext, invoice_id: uuid.UUID) -> InvoiceOut:
    invoice = await invoicing.get_invoice(db, ctx=ctx, invoice_id=invoice_id)
    return invoice_out(
        invoice,
        today=gym_today(ctx.gym),
        items=await invoicing.invoice_items(db, invoice),
        pending=await invoicing.pending_total(db, invoice.id),
    )


@router.get(
    "",
    response_model=Page[InvoiceOut],
    responses=error_responses(401, 403, 404, 422),
    summary="Invoice history with filters",
)
async def list_invoices(
    ctx: InvoicesReader,
    db: DbSession,
    page: PaginationDep,
    status_filter: Annotated[InvoiceStatus | None, Query(alias="status")] = None,
    member_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    outstanding: bool = False,
) -> Page[InvoiceOut]:
    rows, total = await invoicing.list_invoices(
        db,
        ctx=ctx,
        query=invoicing.InvoiceListQuery(
            status=status_filter,
            member_id=member_id,
            q=q,
            date_from=date_from,
            date_to=date_to,
            outstanding_only=outstanding,
            limit=page.limit,
            offset=page.offset,
        ),
    )
    today = gym_today(ctx.gym)
    return Page[InvoiceOut](
        items=[invoice_out(i, today=today) for i in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/{invoice_id}", response_model=InvoiceOut, responses=error_responses(401, 403, 404))
async def get_invoice(invoice_id: uuid.UUID, ctx: InvoicesReader, db: DbSession) -> InvoiceOut:
    return await _present(db, ctx, invoice_id)


@router.patch(
    "/{invoice_id}",
    response_model=InvoiceOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Adjust due date or notes (amounts of an issued invoice never change; audited)",
)
async def update_invoice(
    invoice_id: uuid.UUID,
    payload: InvoiceUpdate,
    ctx: InvoicesManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> InvoiceOut:
    await invoicing.update_invoice(
        db,
        ctx=ctx,
        invoice_id=invoice_id,
        due_date=payload.due_date,
        notes=payload.notes or None,
        notes_set="notes" in payload.model_fields_set,
        meta=meta,
    )
    return await _present(db, ctx, invoice_id)


@router.post(
    "/{invoice_id}/cancel",
    response_model=InvoiceOut,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Cancel an invoice that holds no money (refund payments first)",
)
async def cancel_invoice(
    invoice_id: uuid.UUID,
    payload: ReasonRequest,
    ctx: InvoicesManager,
    db: DbSession,
    meta: RequestMetaDep,
) -> InvoiceOut:
    await invoicing.cancel_invoice(
        db, ctx=ctx, invoice_id=invoice_id, reason=payload.reason, meta=meta
    )
    return await _present(db, ctx, invoice_id)


@router.post(
    "/from-subscription/{subscription_id}",
    status_code=status.HTTP_201_CREATED,
    response_model=InvoiceOut,
    responses=error_responses(401, 403, 404, 409),
    summary="Issue the invoice for a subscription sold before invoicing existed",
)
async def invoice_subscription(
    subscription_id: uuid.UUID, ctx: InvoicesManager, db: DbSession, meta: RequestMetaDep
) -> InvoiceOut:
    invoice = await invoicing.generate_missing_invoice(
        db, ctx=ctx, subscription_id=subscription_id, meta=meta
    )
    return await _present(db, ctx, invoice.id)


@router.get(
    "/{invoice_id}/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}, **error_responses(401, 403, 404)},
    summary="Invoice as PDF (printable)",
)
async def invoice_pdf(
    invoice_id: uuid.UUID, ctx: InvoicesReader, db: DbSession, download: bool = False
) -> Response:
    invoice = await invoicing.get_invoice(db, ctx=ctx, invoice_id=invoice_id)
    items = await invoicing.invoice_items(db, invoice)
    paid = list(
        await db.scalars(
            select(Payment).where(Payment.invoice_id == invoice.id).order_by(Payment.paid_at)
        )
    )
    content = pdf.invoice_pdf(
        invoice,
        items,
        paid,
        status=invoice.effective_status(gym_today(ctx.gym)).value,
        timezone=ctx.gym.timezone,
    )
    disposition = "attachment" if download else "inline"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{disposition}; filename="{invoice.invoice_number}.pdf"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get(
    "/{invoice_id}/payments",
    response_model=list[PaymentOut],
    responses=error_responses(401, 403, 404),
)
async def invoice_payments(
    invoice_id: uuid.UUID, ctx: PaymentsReader, db: DbSession
) -> list[PaymentOut]:
    invoice = await invoicing.get_invoice(db, ctx=ctx, invoice_id=invoice_id)
    member = await db.get(Member, invoice.member_id)
    assert member is not None  # noqa: S101
    rows = await db.scalars(
        select(Payment).where(Payment.invoice_id == invoice.id).order_by(Payment.created_at)
    )
    return [payment_out(p, member, invoice) for p in rows]


@router.post(
    "/{invoice_id}/payments",
    status_code=status.HTTP_201_CREATED,
    response_model=PaymentOut,
    responses={
        200: {"model": PaymentOut, "description": "Idempotent replay"},
        **error_responses(401, 403, 404, 409, 422),
    },
    summary="Record a cash, bank-transfer or other payment (transfers stay pending until verified)",
)
async def record_payment(
    invoice_id: uuid.UUID,
    payload: PaymentCreate,
    response: Response,
    ctx: PaymentsRecorder,
    db: DbSession,
    meta: RequestMetaDep,
    idempotency_key: IdempotencyHeader = None,
) -> PaymentOut:
    payment, created = await payments.record_payment(
        db,
        ctx=ctx,
        invoice_id=invoice_id,
        data=payments.RecordPayment(
            method=PaymentMethod(payload.method),
            amount=payload.amount,
            method_label=payload.method_label,
            reference=payload.reference,
            notes=payload.notes,
            paid_on=payload.paid_on,
            idempotency_key=payload.idempotency_key or idempotency_key,
        ),
        meta=meta,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    detail = await payments.payment_detail(db, ctx=ctx, payment_id=payment.id)
    return payment_out(detail[0], detail[1], detail[2])


@router.post(
    "/{invoice_id}/online-payments",
    status_code=status.HTTP_201_CREATED,
    response_model=OnlineCheckoutOut,
    responses=error_responses(401, 403, 404, 409, 422, 502),
    summary="Start an eSewa or Khalti checkout (completes only after provider verification)",
)
async def start_online_payment(
    invoice_id: uuid.UUID,
    payload: OnlinePaymentCreate,
    ctx: PaymentsRecorder,
    db: DbSession,
    settings: SettingsDep,
    gateways: GatewaysDep,
    meta: RequestMetaDep,
) -> OnlineCheckoutOut:
    started = await online_payments.start_online_payment(
        db,
        ctx=ctx,
        invoice_id=invoice_id,
        provider=PaymentMethod(payload.provider),
        amount=payload.amount,
        idempotency_key=payload.idempotency_key,
        settings=settings,
        gateways=gateways,
        meta=meta,
    )
    detail = await payments.payment_detail(db, ctx=ctx, payment_id=started.payment.id)
    return OnlineCheckoutOut(
        payment=payment_out(detail[0], detail[1], detail[2]),
        checkout=CheckoutOut(
            method="POST" if started.checkout.method == "POST" else "GET",
            url=started.checkout.url,
            fields=started.checkout.fields,
        ),
    )
