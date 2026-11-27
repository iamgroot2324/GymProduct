"""Invoice and receipt PDFs (fpdf2, pure Python).

Documents are rendered from the invoice snapshot, so a PDF downloaded today matches one
downloaded when the invoice was issued even if the member profile or plan has changed since.

Limitation: the built-in PDF fonts cover Latin-1 only. Characters outside it (e.g. names in
Devanagari) are replaced with "?"; embedding a Unicode font (e.g. Noto Sans) is a follow-up.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from fpdf import FPDF

from app.core.money import format_amount
from app.models import Invoice, InvoiceItem, Payment, PaymentRefund

METHOD_LABELS = {
    "cash": "Cash",
    "bank_transfer": "Bank transfer",
    "esewa": "eSewa",
    "khalti": "Khalti",
    "other": "Other",
}


def _t(value: object) -> str:
    return str(value if value is not None else "").encode("latin-1", "replace").decode("latin-1")


class _Document(FPDF):
    def __init__(self, title: str) -> None:
        super().__init__(format="A4")
        self.set_margins(15, 15, 15)
        self.set_auto_page_break(auto=True, margin=18)
        self.set_title(title)
        self.set_creator("GymNexus AI")
        self.add_page()

    def heading(self, invoice: Invoice, title: str) -> None:
        self.set_font("Helvetica", "B", 16)
        self.cell(0, 8, _t(invoice.business_name), new_x="LMARGIN", new_y="NEXT")
        self.set_font("Helvetica", "", 9)
        if invoice.business_address:
            self.multi_cell(0, 4.5, _t(invoice.business_address), new_x="LMARGIN", new_y="NEXT")
        if invoice.tax_id:
            self.cell(
                0,
                4.5,
                _t(f"{invoice.tax_id_label}: {invoice.tax_id}"),
                new_x="LMARGIN",
                new_y="NEXT",
            )
        self.ln(4)
        self.set_font("Helvetica", "B", 20)
        self.cell(0, 10, title, new_x="LMARGIN", new_y="NEXT")
        self.ln(1)

    def pair(self, label: str, value: str, bold: bool = False) -> None:
        self.set_font("Helvetica", "", 10)
        self.cell(45, 6, _t(label))
        self.set_font("Helvetica", "B" if bold else "", 10)
        self.cell(0, 6, _t(value), new_x="LMARGIN", new_y="NEXT")

    def money_row(self, label: str, amount: str, bold: bool = False) -> None:
        self.set_font("Helvetica", "B" if bold else "", 10)
        self.cell(130, 6, _t(label), align="R")
        self.cell(0, 6, _t(amount), align="R", new_x="LMARGIN", new_y="NEXT")


def invoice_pdf(
    invoice: Invoice,
    items: list[InvoiceItem],
    payments: list[Payment],
    *,
    status: str,
    timezone: str,
) -> bytes:
    pdf = _Document(f"Invoice {invoice.invoice_number}")
    pdf.heading(invoice, "INVOICE")
    pdf.pair("Invoice number", invoice.invoice_number, bold=True)
    pdf.pair("Issue date", invoice.issue_date.isoformat())
    pdf.pair("Due date", invoice.due_date.isoformat())
    pdf.pair("Status", status.replace("_", " ").title())
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 6, "Bill to", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    for line in (
        f"{invoice.member_name} ({invoice.member_code})",
        invoice.member_email,
        invoice.member_phone,
    ):
        if line:
            pdf.cell(0, 5, _t(line), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    cur = invoice.currency
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_fill_color(235, 245, 240)
    pdf.cell(100, 7, "Description", border="B", fill=True)
    pdf.cell(15, 7, "Qty", border="B", align="R", fill=True)
    pdf.cell(30, 7, "Unit price", border="B", align="R", fill=True)
    pdf.cell(0, 7, "Amount", border="B", align="R", fill=True, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    for item in items:
        pdf.cell(100, 7, _t(item.description[:70]))
        pdf.cell(15, 7, str(item.quantity), align="R")
        pdf.cell(30, 7, format_amount(item.unit_price), align="R")
        pdf.cell(
            0,
            7,
            format_amount(item.unit_price * item.quantity),
            align="R",
            new_x="LMARGIN",
            new_y="NEXT",
        )
    pdf.ln(2)
    pdf.money_row("Subtotal", f"{cur} {format_amount(invoice.subtotal)}")
    if invoice.discount_total:
        pdf.money_row("Discount", f"- {cur} {format_amount(invoice.discount_total)}")
    if invoice.tax_rate:
        pdf.money_row(
            f"{invoice.tax_label} ({invoice.tax_rate}%)",
            f"{cur} {format_amount(invoice.tax_amount)}",
        )
    pdf.money_row("Total", f"{cur} {format_amount(invoice.total)}", bold=True)
    pdf.money_row("Paid", f"{cur} {format_amount(invoice.amount_paid)}")
    pdf.money_row("Balance due", f"{cur} {format_amount(invoice.balance_due)}", bold=True)

    received = [p for p in payments if p.paid_at is not None]
    if received:
        zone = ZoneInfo(timezone)
        pdf.ln(4)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 6, "Payments", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        for p in received:
            assert p.paid_at is not None  # noqa: S101
            line = (
                f"{p.paid_at.astimezone(zone):%Y-%m-%d}  {p.receipt_number or ''}  "
                f"{METHOD_LABELS.get(p.method, p.method)}  {cur} {format_amount(p.amount)}"
            )
            if p.refunded_amount:
                line += f"  (refunded {format_amount(p.refunded_amount)})"
            pdf.cell(0, 5, _t(line), new_x="LMARGIN", new_y="NEXT")
    if invoice.notes or invoice.footer:
        pdf.ln(4)
        pdf.set_font("Helvetica", "", 9)
        for text in (invoice.notes, invoice.footer):
            if text:
                pdf.multi_cell(0, 4.5, _t(text), new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def receipt_pdf(
    payment: Payment, invoice: Invoice, refunds: list[PaymentRefund], *, timezone: str
) -> bytes:
    pdf = _Document(f"Receipt {payment.receipt_number}")
    pdf.heading(invoice, "PAYMENT RECEIPT")
    zone = ZoneInfo(timezone)
    paid_at: datetime | None = payment.paid_at
    pdf.pair("Receipt number", payment.receipt_number or "-", bold=True)
    pdf.pair("Date", paid_at.astimezone(zone).strftime("%Y-%m-%d %H:%M") if paid_at else "-")
    pdf.pair("Received from", f"{invoice.member_name} ({invoice.member_code})")
    pdf.pair("For invoice", invoice.invoice_number)
    method = METHOD_LABELS.get(payment.method, payment.method)
    if payment.method_label:
        method = f"{method} - {payment.method_label}"
    pdf.pair("Payment method", method)
    if payment.reference:
        pdf.pair("Reference", payment.reference)
    if payment.provider_transaction_id:
        pdf.pair("Transaction ID", payment.provider_transaction_id)
    pdf.ln(3)
    pdf.pair("Amount received", f"{payment.currency} {format_amount(payment.amount)}", bold=True)
    for refund in refunds:
        pdf.pair(
            "Refunded",
            f"{payment.currency} {format_amount(refund.amount)} on "
            f"{refund.refunded_at.astimezone(zone):%Y-%m-%d} - {refund.reason}",
        )
    pdf.pair("Invoice balance now", f"{invoice.currency} {format_amount(invoice.balance_due)}")
    if invoice.footer:
        pdf.ln(4)
        pdf.set_font("Helvetica", "", 9)
        pdf.multi_cell(0, 4.5, _t(invoice.footer), new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())
