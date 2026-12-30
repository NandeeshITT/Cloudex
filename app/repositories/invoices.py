"""Invoice queries and the gap-free document counter."""

import uuid
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import Select, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from app.db.models import DocumentCounter, Invoice, Order
from app.domain.enums import DocumentType
from app.repositories.orders import OrderScope


@dataclass(frozen=True)
class InvoiceRow:
    invoice: Invoice
    order_number: int


class DocumentCounterRepository(Protocol):
    def take_next_number(self, doc_type: DocumentType, period: str) -> int: ...


class InvoiceRepository(Protocol):
    def add_invoice(self, invoice: Invoice) -> None: ...

    def get_invoice(self, invoice_id: uuid.UUID, scope: OrderScope) -> InvoiceRow | None: ...

    def list_invoices(self, scope: OrderScope, limit: int, offset: int) -> list[InvoiceRow]: ...


class SqlDocumentCounterRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def take_next_number(self, doc_type: DocumentType, period: str) -> int:
        """The next gap-free number for this document type and year.

        The counter row stays locked until the caller's transaction ends. If that
        transaction rolls back, the increment rolls back too, so no number is lost.
        """
        # 1. The first document of the year creates the row. If two transactions try
        #    at once, the second waits, then does nothing.
        self._session.execute(
            insert(DocumentCounter)
            .values(doc_type=doc_type, period=period, last_number=0)
            .on_conflict_do_nothing()
        )
        # 2. Lock the row: anyone else numbering a document of this type waits here.
        # 3. populate_existing: read the value again now that we hold the lock,
        #    instead of reusing anything loaded earlier in this session.
        counter = self._session.scalars(
            select(DocumentCounter)
            .where(DocumentCounter.doc_type == doc_type, DocumentCounter.period == period)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one()
        counter.last_number += 1
        return counter.last_number


class SqlInvoiceRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_invoice(self, invoice: Invoice) -> None:
        self._session.add(invoice)

    def get_invoice(self, invoice_id: uuid.UUID, scope: OrderScope) -> InvoiceRow | None:
        query = _build_invoice_query().options(selectinload(Invoice.items)).where(Invoice.id == invoice_id)
        result = self._session.execute(_limit_to_scope(query, scope)).first()
        return InvoiceRow(*result) if result else None

    def list_invoices(self, scope: OrderScope, limit: int, offset: int) -> list[InvoiceRow]:
        query = _build_invoice_query().order_by(Invoice.issued_at.desc(), Invoice.number.desc())
        query = query.limit(limit).offset(offset)
        return [InvoiceRow(*result) for result in self._session.execute(_limit_to_scope(query, scope))]


def _build_invoice_query() -> Select:
    return select(Invoice, Order.number).join(Order, Order.id == Invoice.order_id)


def _limit_to_scope(query: Select, scope: OrderScope) -> Select:
    """Invoices follow their order: same people may see them."""
    if scope.customer_id is not None:
        return query.where(Order.customer_id == scope.customer_id)
    if scope.partner_id is not None:
        return query.where(Order.partner_id == scope.partner_id)
    return query
