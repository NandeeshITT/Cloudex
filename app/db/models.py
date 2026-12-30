"""Database tables. Constraints here are the last line of defence for business rules."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.domain.enums import (
    DocumentType,
    OrderStatus,
    PaymentEventStatus,
    PaymentMode,
    Role,
)

# Column types used by many tables.
UUIDPrimaryKey = Annotated[
    uuid.UUID, mapped_column(primary_key=True, default=uuid.uuid4)
]
Timestamp = Annotated[datetime, mapped_column(server_default=func.now())]
Paise = Annotated[int, mapped_column(BigInteger)]


def build_enum_check(column: str, allowed_values: type[StrEnum]) -> CheckConstraint:
    """CHECK that a text column holds one of the enum's values."""
    quoted_values = ", ".join(f"'{allowed_value.value}'" for allowed_value in allowed_values)
    return CheckConstraint(f"{column} IN ({quoted_values})", name=f"{column}_valid")


# --- People ---


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        build_enum_check("role", Role),
    )

    id: Mapped[UUIDPrimaryKey]
    email: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
    full_name: Mapped[str]
    role: Mapped[str]
    created_at: Mapped[Timestamp]


class Partner(Base):
    __tablename__ = "partners"
    __table_args__ = (
        CheckConstraint(
            "commission_bps BETWEEN 0 AND 10000", name="commission_bps_range"
        ),
    )

    id: Mapped[UUIDPrimaryKey]
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), unique=True)
    commission_bps: Mapped[int]
    # Business address. Not printed on invoices: those come from the admin.
    address: Mapped[str]
    created_at: Mapped[Timestamp]

    # Tells SQLAlchemy a partner needs its user, so the user is inserted first.
    user: Mapped[User] = relationship()


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[UUIDPrimaryKey]
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), unique=True)
    # NULL means a direct customer of the admin.
    partner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("partners.id"), index=True
    )
    billing_address: Mapped[str]
    created_at: Mapped[Timestamp]

    # Tells SQLAlchemy a customer needs its user, so the user is inserted first.
    user: Mapped[User] = relationship()


# --- Catalog and orders ---


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("price_paise > 0", name="price_positive"),
        CheckConstraint("allows_online OR allows_offline", name="has_payment_mode"),
    )

    id: Mapped[UUIDPrimaryKey]
    name: Mapped[str]
    price_paise: Mapped[Paise]
    allows_online: Mapped[bool]
    allows_offline: Mapped[bool]
    is_archived: Mapped[bool] = mapped_column(server_default=false())
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp] = mapped_column(onupdate=func.now())


# Two active products can't share a name (ignoring case). Archived names can be reused.
Index(
    "uq_products_active_name",
    func.lower(Product.name),
    unique=True,
    postgresql_where=text("NOT is_archived"),
)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("customer_id", "client_order_id"),
        build_enum_check("payment_mode", PaymentMode),
        build_enum_check("status", OrderStatus),
        CheckConstraint("total_paise > 0", name="total_positive"),
    )

    id: Mapped[UUIDPrimaryKey]
    # Readable number (shown as ORD/000123), filled in by PostgreSQL.
    # Gaps are allowed, so it doesn't need the locked document counter.
    number: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), unique=True
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"))
    # Copied from the customer when the order is placed.
    partner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("partners.id"), index=True
    )
    # Chosen by the client, so a retried request finds the original order.
    client_order_id: Mapped[uuid.UUID]
    payment_mode: Mapped[str]
    status: Mapped[str]
    total_paise: Mapped[Paise]
    payment_reference: Mapped[str | None] = mapped_column(unique=True)
    created_at: Mapped[Timestamp]
    updated_at: Mapped[Timestamp] = mapped_column(onupdate=func.now())

    # The order's lines. The relationship also makes SQLAlchemy insert the
    # order before its lines (the lesson from partners and customers).
    items: Mapped[list["OrderItem"]] = relationship(order_by="OrderItem.product_name")


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        UniqueConstraint("order_id", "product_id"),
        CheckConstraint("unit_price_paise > 0", name="unit_price_positive"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
    )

    id: Mapped[UUIDPrimaryKey]
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    # Copied from the product, so later edits never change this order.
    product_name: Mapped[str]
    unit_price_paise: Mapped[Paise]
    quantity: Mapped[int]


# --- Money and history ---


class PaymentEvent(Base):
    __tablename__ = "payment_events"
    __table_args__ = (build_enum_check("status", PaymentEventStatus),)

    id: Mapped[UUIDPrimaryKey]
    # Unique, so a repeated gateway callback cannot be processed twice.
    event_id: Mapped[str] = mapped_column(unique=True)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    status: Mapped[str]
    received_at: Mapped[Timestamp]


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (CheckConstraint("total_paise > 0", name="total_positive"),)

    id: Mapped[UUIDPrimaryKey]
    number: Mapped[str] = mapped_column(unique=True)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), unique=True)
    total_paise: Mapped[Paise]
    # Copied when the invoice is issued, so it never changes afterwards.
    billing_name: Mapped[str]
    billing_email: Mapped[str]
    billing_address: Mapped[str]
    partner_name: Mapped[str | None]
    issued_at: Mapped[Timestamp] = mapped_column(index=True)

    # Relationships make SQLAlchemy insert the invoice before its lines and commission.
    items: Mapped[list["InvoiceItem"]] = relationship(order_by="InvoiceItem.product_name")
    commission: Mapped["CommissionEntry | None"] = relationship()


class InvoiceItem(Base):
    """An invoice line, copied from the order, so the invoice is complete on its own."""

    __tablename__ = "invoice_items"
    __table_args__ = (
        UniqueConstraint("invoice_id", "product_id"),
        CheckConstraint("unit_price_paise > 0", name="unit_price_positive"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint(
            "line_total_paise = unit_price_paise * quantity", name="line_total_correct"
        ),
    )

    id: Mapped[UUIDPrimaryKey]
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("products.id"))
    product_name: Mapped[str]
    unit_price_paise: Mapped[Paise]
    quantity: Mapped[int]
    line_total_paise: Mapped[Paise]


class DocumentCounter(Base):
    """Last gap-free number used, per document type and financial year.

    The row is locked (SELECT ... FOR UPDATE) while a document is numbered.
    """

    __tablename__ = "document_counters"
    __table_args__ = (
        build_enum_check("doc_type", DocumentType),
        CheckConstraint("period ~ '^[0-9]{4}-[0-9]{2}$'", name="period_format"),
        CheckConstraint("last_number >= 0", name="last_number_valid"),
    )

    doc_type: Mapped[str] = mapped_column(primary_key=True)
    # Financial year, e.g. "2026-27".
    period: Mapped[str] = mapped_column(primary_key=True)
    last_number: Mapped[int]


class CommissionEntry(Base):
    __tablename__ = "commission_entries"
    __table_args__ = (
        CheckConstraint(
            "commission_bps BETWEEN 0 AND 10000", name="commission_bps_range"
        ),
        CheckConstraint("amount_paise >= 0", name="amount_not_negative"),
        Index(None, "partner_id", "created_at"),
    )

    id: Mapped[UUIDPrimaryKey]
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id"), unique=True
    )
    partner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partners.id"))
    # The rate used for this invoice, not the partner's current rate.
    commission_bps: Mapped[int]
    amount_paise: Mapped[Paise]
    created_at: Mapped[Timestamp]


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[UUIDPrimaryKey]
    # NULL when the payment gateway, not a user, caused the change.
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str]
    entity_type: Mapped[str]
    entity_id: Mapped[uuid.UUID]
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[Timestamp]
