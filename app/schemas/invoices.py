"""Invoice responses. Commission is never shown on an invoice."""

import uuid
from datetime import datetime

from pydantic import BaseModel


class InvoiceLineOut(BaseModel):
    product_id: uuid.UUID
    product_name: str
    unit_price_paise: int
    quantity: int
    line_total_paise: int


class InvoiceSummaryOut(BaseModel):
    id: uuid.UUID
    number: str  # e.g. INV/2627/000001
    order_id: uuid.UUID
    order_number: str  # e.g. ORD/000007
    issued_at: datetime
    total_paise: int
    billing_name: str
    partner_name: str | None


class InvoiceOut(InvoiceSummaryOut):
    billing_email: str
    billing_address: str
    items: list[InvoiceLineOut]
