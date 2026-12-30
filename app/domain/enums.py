"""Allowed values for roles, statuses and payment modes."""

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "ADMIN"
    PARTNER = "PARTNER"
    CUSTOMER = "CUSTOMER"


class PaymentMode(StrEnum):
    ONLINE = "ONLINE"
    OFFLINE = "OFFLINE"


class OrderStatus(StrEnum):
    PENDING_PAYMENT = "PENDING_PAYMENT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    PAID = "PAID"
    FAILED = "FAILED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class DocumentType(StrEnum):
    """Documents that need gap-free numbers. Credit notes would be added here."""

    INVOICE = "INVOICE"


class AuditAction(StrEnum):
    """What happened, as written to the audit log. Each feature adds its own."""

    PRODUCT_CREATED = "PRODUCT_CREATED"
    PRODUCT_UPDATED = "PRODUCT_UPDATED"
    PRODUCT_ARCHIVED = "PRODUCT_ARCHIVED"
    PRODUCT_UNARCHIVED = "PRODUCT_UNARCHIVED"
    PARTNER_CREATED = "PARTNER_CREATED"
    PARTNER_COMMISSION_CHANGED = "PARTNER_COMMISSION_CHANGED"
    CUSTOMER_CREATED = "CUSTOMER_CREATED"
    ORDER_PLACED = "ORDER_PLACED"
    ORDER_CANCELLED = "ORDER_CANCELLED"
    ORDER_PAID = "ORDER_PAID"
    ORDER_PAYMENT_FAILED = "ORDER_PAYMENT_FAILED"
    PAYMENT_IGNORED = "PAYMENT_IGNORED"
    ORDER_REJECTED = "ORDER_REJECTED"


class PaymentEventStatus(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
