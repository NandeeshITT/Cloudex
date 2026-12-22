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


class PaymentEventStatus(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
