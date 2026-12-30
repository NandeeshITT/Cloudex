"""Reading invoices. Invoices are created only by BillingService.mark_order_paid."""

import uuid

from app.adapters.security import CurrentUser
from app.domain.errors import NotFoundError
from app.repositories.invoices import InvoiceRepository, InvoiceRow
from app.repositories.partners import CustomerRepository, PartnerRepository
from app.services.scope import get_order_scope


class InvoiceService:
    def __init__(
        self,
        invoices: InvoiceRepository,
        customers: CustomerRepository,
        partners: PartnerRepository,
    ) -> None:
        self._invoices = invoices
        self._customers = customers
        self._partners = partners

    def list_invoices(self, actor: CurrentUser, limit: int, offset: int) -> list[InvoiceRow]:
        return self._invoices.list_invoices(get_order_scope(actor, self._customers, self._partners), limit, offset)

    def get_invoice(self, actor: CurrentUser, invoice_id: uuid.UUID) -> InvoiceRow:
        invoice_row = self._invoices.get_invoice(invoice_id, get_order_scope(actor, self._customers, self._partners))
        if invoice_row is None:
            # Also when it exists but isn't theirs: 404, not 403.
            raise NotFoundError("INVOICE_NOT_FOUND", "Invoice does not exist")
        return invoice_row
