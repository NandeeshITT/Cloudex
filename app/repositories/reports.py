"""Report queries: sums and counts done by PostgreSQL, not in Python.

PostgreSQL returns SUM of a bigint column as numeric (a Decimal in Python), so
every total is turned back into an int: money stays whole paise everywhere.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session

from app.db.models import CommissionEntry, Invoice, InvoiceItem, Order, Partner, User


@dataclass(frozen=True)
class SalesRow:
    partner_id: uuid.UUID | None  # None: direct sales
    partner_name: str | None
    invoice_count: int
    total_paise: int
    commission_paise: int


@dataclass(frozen=True)
class CommissionRow:
    invoice_number: str
    issued_at: datetime
    invoice_total_paise: int
    commission_bps: int
    amount_paise: int


@dataclass(frozen=True)
class ProductRow:
    product_id: uuid.UUID
    product_name: str
    quantity: int
    total_paise: int


class ReportRepository(Protocol):
    def get_sales_by_partner(self, start: datetime, end: datetime) -> list[SalesRow]: ...

    def get_commission_entries(self, partner_id: uuid.UUID, start: datetime, end: datetime) -> list[CommissionRow]: ...

    def get_all_time_commission(self, partner_id: uuid.UUID) -> int: ...

    def get_customer_spend(
        self, customer_id: uuid.UUID, period: tuple[datetime, datetime] | None = None
    ) -> tuple[int, int]: ...

    def get_products_bought(
        self, customer_id: uuid.UUID, period: tuple[datetime, datetime] | None = None
    ) -> list[ProductRow]: ...


class SqlReportRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_sales_by_partner(self, start: datetime, end: datetime) -> list[SalesRow]:
        """Invoices issued in [start, end), one row per partner and one for direct sales."""
        partner_user = User
        query = (
            select(
                Order.partner_id,
                partner_user.full_name,
                func.count(Invoice.id),
                func.coalesce(func.sum(Invoice.total_paise), 0),
                func.coalesce(func.sum(CommissionEntry.amount_paise), 0),
            )
            .join(Order, Order.id == Invoice.order_id)
            .outerjoin(CommissionEntry, CommissionEntry.invoice_id == Invoice.id)
            .outerjoin(Partner, Partner.id == Order.partner_id)
            .outerjoin(partner_user, partner_user.id == Partner.user_id)
            .where(Invoice.issued_at >= start, Invoice.issued_at < end)
            .group_by(Order.partner_id, partner_user.full_name)
            .order_by(partner_user.full_name.nulls_first())
        )
        return [
            SalesRow(partner_id, partner_name, int(invoice_count), int(total_paise), int(commission_paise))
            for partner_id, partner_name, invoice_count, total_paise, commission_paise
            in self._session.execute(query)
        ]

    def get_commission_entries(self, partner_id: uuid.UUID, start: datetime, end: datetime) -> list[CommissionRow]:
        query = (
            select(
                Invoice.number,
                Invoice.issued_at,
                Invoice.total_paise,
                CommissionEntry.commission_bps,
                CommissionEntry.amount_paise,
            )
            .join(Invoice, Invoice.id == CommissionEntry.invoice_id)
            .where(
                CommissionEntry.partner_id == partner_id,
                CommissionEntry.created_at >= start,
                CommissionEntry.created_at < end,
            )
            .order_by(CommissionEntry.created_at, Invoice.number)
        )
        return [CommissionRow(*result) for result in self._session.execute(query)]

    def get_all_time_commission(self, partner_id: uuid.UUID) -> int:
        """Partner earnings are simply the sum of their ledger entries."""
        query = select(func.coalesce(func.sum(CommissionEntry.amount_paise), 0)).where(
            CommissionEntry.partner_id == partner_id
        )
        return int(self._session.scalar(query))

    def get_customer_spend(
        self, customer_id: uuid.UUID, period: tuple[datetime, datetime] | None = None
    ) -> tuple[int, int]:
        """(number of invoices, total paid) for one customer: all time, or within [start, end)."""
        query = (
            select(func.count(Invoice.id), func.coalesce(func.sum(Invoice.total_paise), 0))
            .join(Order, Order.id == Invoice.order_id)
            .where(Order.customer_id == customer_id)
        )
        invoice_count, total_paise = self._session.execute(_limit_to_period(query, period)).one()
        return int(invoice_count), int(total_paise)

    def get_products_bought(
        self, customer_id: uuid.UUID, period: tuple[datetime, datetime] | None = None
    ) -> list[ProductRow]:
        """Each product the customer has paid for, with the name from their latest invoice."""
        latest_name = func.array_agg(
            aggregate_order_by(InvoiceItem.product_name, Invoice.issued_at.desc())
        )[1]
        total_paid = func.sum(InvoiceItem.line_total_paise)
        query = (
            select(InvoiceItem.product_id, latest_name, func.sum(InvoiceItem.quantity), total_paid)
            .join(Invoice, Invoice.id == InvoiceItem.invoice_id)
            .join(Order, Order.id == Invoice.order_id)
            .where(Order.customer_id == customer_id)
        )
        query = _limit_to_period(query, period).group_by(InvoiceItem.product_id).order_by(total_paid.desc())
        return [ProductRow(product_id, product_name, int(quantity), int(total_paise))
                for product_id, product_name, quantity, total_paise in self._session.execute(query)]


def _limit_to_period(query, period: tuple[datetime, datetime] | None):
    """Only invoices issued in [start, end); no period means all time."""
    if period is None:
        return query
    start, end = period
    return query.where(Invoice.issued_at >= start, Invoice.issued_at < end)
