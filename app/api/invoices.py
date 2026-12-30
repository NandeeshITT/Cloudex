"""Invoice endpoints (read only: invoices are created when an order is paid)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.dependencies import CurrentUserDep, SessionDep
from app.domain.numbering import format_order_number
from app.repositories.invoices import InvoiceRow, SqlInvoiceRepository
from app.repositories.partners import SqlCustomerRepository, SqlPartnerRepository
from app.schemas.invoices import InvoiceLineOut, InvoiceOut, InvoiceSummaryOut
from app.services.invoices import InvoiceService

router = APIRouter(prefix="/api/invoices", tags=["invoices"])


def _build_invoice_service(session: SessionDep) -> InvoiceService:
    return InvoiceService(
        SqlInvoiceRepository(session), SqlCustomerRepository(session), SqlPartnerRepository(session)
    )


ServiceDep = Annotated[InvoiceService, Depends(_build_invoice_service)]


def _build_invoice_summary(invoice_row: InvoiceRow) -> InvoiceSummaryOut:
    invoice = invoice_row.invoice
    return InvoiceSummaryOut(
        id=invoice.id,
        number=invoice.number,
        order_id=invoice.order_id,
        order_number=format_order_number(invoice_row.order_number),
        issued_at=invoice.issued_at,
        total_paise=invoice.total_paise,
        billing_name=invoice.billing_name,
        partner_name=invoice.partner_name,
    )


def _build_invoice_details(invoice_row: InvoiceRow) -> InvoiceOut:
    invoice = invoice_row.invoice
    return InvoiceOut(
        **_build_invoice_summary(invoice_row).model_dump(),
        billing_email=invoice.billing_email,
        billing_address=invoice.billing_address,
        items=[
            InvoiceLineOut(
                product_id=item.product_id,
                product_name=item.product_name,
                unit_price_paise=item.unit_price_paise,
                quantity=item.quantity,
                line_total_paise=item.line_total_paise,
            )
            for item in invoice.items
        ],
    )


@router.get("")
def list_invoices(
    user: CurrentUserDep,
    service: ServiceDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[InvoiceSummaryOut]:
    return [_build_invoice_summary(invoice_row) for invoice_row in service.list_invoices(user, limit, offset)]


@router.get("/{invoice_id}")
def get_invoice(invoice_id: uuid.UUID, user: CurrentUserDep, service: ServiceDep) -> InvoiceOut:
    return _build_invoice_details(service.get_invoice(user, invoice_id))
