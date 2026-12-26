"""Report responses. All money in paise."""

import uuid
from datetime import datetime

from pydantic import BaseModel


class PartnerSales(BaseModel):
    partner_id: uuid.UUID
    partner_name: str
    invoice_count: int
    total_paise: int
    commission_paise: int
    net_paise: int  # what the business keeps: total - commission


class DirectSales(BaseModel):
    invoice_count: int
    total_paise: int


class RevenueReport(BaseModel):
    month: str
    invoice_count: int
    total_paise: int
    commission_paise: int
    net_paise: int
    direct: DirectSales
    partners: list[PartnerSales]


class CommissionLine(BaseModel):
    invoice_number: str
    issued_at: datetime
    invoice_total_paise: int
    commission_bps: int  # the rate used for this invoice
    amount_paise: int


class CommissionReport(BaseModel):
    month: str
    partner_id: uuid.UUID
    partner_name: str
    month_total_paise: int
    all_time_total_paise: int
    entries: list[CommissionLine]


class ProductSpend(BaseModel):
    product_id: uuid.UUID
    product_name: str
    quantity: int
    total_paise: int


class SpendReport(BaseModel):
    month: str | None  # None: all time
    invoice_count: int
    total_spent_paise: int
    products: list[ProductSpend]
