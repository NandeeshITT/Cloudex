"""Marking an order paid: the invoice, its gap-free number and the commission.

Used by the payment callback (online orders) and by admin approval (offline orders).
This service never commits: the caller does, so the status change, invoice,
commission and audit entry are saved together or not at all.
"""

import uuid
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.adapters.clock import Clock
from app.db.models import (
    CommissionEntry,
    Customer,
    Invoice,
    InvoiceItem,
    Order,
    Partner,
    User,
)
from app.domain.commission import calculate_commission
from app.domain.enums import AuditAction, DocumentType, OrderStatus
from app.domain.numbering import format_invoice_number, get_financial_year
from app.domain.orders import ensure_status_change
from app.repositories.audit import AuditRepository
from app.repositories.invoices import DocumentCounterRepository, InvoiceRepository


class BillingService:
    def __init__(
        self,
        session: Session,
        invoices: InvoiceRepository,
        counters: DocumentCounterRepository,
        audit: AuditRepository,
        clock: Clock,
        business_timezone: ZoneInfo,
    ) -> None:
        self._session = session
        self._invoices = invoices
        self._counters = counters
        self._audit = audit
        self._clock = clock
        self._timezone = business_timezone

    def mark_order_paid(self, order: Order, actor_id: uuid.UUID | None) -> Invoice:
        """Order -> PAID, plus invoice and commission. The order must already be locked.

        actor_id is None when the payment gateway, not a person, caused this.
        """
        ensure_status_change(OrderStatus(order.status), OrderStatus.PAID)
        now = self._clock.now()

        # Read everything the invoice needs first...
        customer = self._session.get_one(Customer, order.customer_id)
        customer_user = self._session.get_one(User, customer.user_id)
        partner = self._session.get(Partner, order.partner_id) if order.partner_id else None
        partner_user = self._session.get_one(User, partner.user_id) if partner else None

        # ...then take the gap-free number. The counter stays locked until commit,
        # so taking it late keeps other invoices waiting for as short a time as possible.
        period = get_financial_year(now, self._timezone)
        sequence_number = self._counters.take_next_number(DocumentType.INVOICE, period)

        invoice = Invoice(
            id=uuid.uuid4(),
            number=format_invoice_number(period, sequence_number),
            order_id=order.id,
            total_paise=order.total_paise,
            # Copied now, so the invoice never changes if the customer's details do.
            billing_name=customer_user.full_name,
            billing_email=customer_user.email,
            billing_address=customer.billing_address,
            partner_name=partner_user.full_name if partner_user else None,
            issued_at=now,
            items=[
                InvoiceItem(
                    product_id=item.product_id,
                    product_name=item.product_name,
                    unit_price_paise=item.unit_price_paise,
                    quantity=item.quantity,
                    line_total_paise=item.unit_price_paise * item.quantity,
                )
                for item in order.items
            ],
        )
        if partner is not None:
            # The ledger stores the rate used today; changing it later won't touch this.
            invoice.commission = CommissionEntry(
                partner_id=partner.id,
                commission_bps=partner.commission_bps,
                amount_paise=calculate_commission(order.total_paise, partner.commission_bps),
                created_at=now,
            )
        self._invoices.add_invoice(invoice)

        previous_status = order.status
        order.status = OrderStatus.PAID
        self._audit.record_action(
            actor_id,
            AuditAction.ORDER_PAID,
            "order",
            order.id,
            {
                "from": previous_status,
                "invoice_number": invoice.number,
                "total_paise": order.total_paise,
                "commission_paise": invoice.commission.amount_paise if invoice.commission else None,
            },
        )
        return invoice
