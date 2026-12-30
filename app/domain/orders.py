"""Order rules. Pure Python: no database, no web framework, fully unit-tested."""

import uuid
from collections.abc import Iterable

from app.domain.enums import OrderStatus, PaymentMode
from app.domain.errors import ConflictError

MAX_LINES = 20  # lines in one request, as sent
MAX_QUANTITY = 100  # per product, after combining repeated lines

# The only status changes allowed. Anything not listed here is refused.
_ALLOWED_STATUS_CHANGES: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.PENDING_PAYMENT: frozenset(
        {OrderStatus.PAID, OrderStatus.FAILED, OrderStatus.CANCELLED}
    ),
    OrderStatus.PENDING_APPROVAL: frozenset(
        {OrderStatus.PAID, OrderStatus.REJECTED, OrderStatus.CANCELLED}
    ),
}


def can_change_status(current_status: OrderStatus, new_status: OrderStatus) -> bool:
    return new_status in _ALLOWED_STATUS_CHANGES.get(current_status, frozenset())


def ensure_status_change(current_status: OrderStatus, new_status: OrderStatus) -> None:
    """Raise unless the order state machine allows current -> new."""
    if not can_change_status(current_status, new_status):
        raise ConflictError(
            "INVALID_STATUS_CHANGE",
            f"An order that is {current_status.value} cannot become {new_status.value}",
        )


def get_starting_status(mode: PaymentMode) -> OrderStatus:
    """Online orders wait for the gateway; offline orders wait for the admin."""
    if mode is PaymentMode.ONLINE:
        return OrderStatus.PENDING_PAYMENT
    return OrderStatus.PENDING_APPROVAL


def combine_order_lines(lines: Iterable[tuple[uuid.UUID, int]]) -> dict[uuid.UUID, int]:
    """[(A, 1), (B, 2), (A, 2)] -> {A: 3, B: 2}, keeping the order products first appeared."""
    combined: dict[uuid.UUID, int] = {}
    for product_id, quantity in lines:
        combined[product_id] = combined.get(product_id, 0) + quantity
    return combined


def find_common_payment_modes(modes_per_product: Iterable[set[PaymentMode]]) -> set[PaymentMode]:
    """Modes allowed by every product: the intersection. Empty means "split the order"."""
    common_modes = set(PaymentMode)
    for modes in modes_per_product:
        common_modes &= modes
    return common_modes
