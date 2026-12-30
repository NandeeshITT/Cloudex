"""Admin approval or rejection of offline orders (bank transfer, cash)."""

import uuid

from sqlalchemy.orm import Session

from app.adapters.security import CurrentUser
from app.db.models import Order
from app.domain.enums import AuditAction, OrderStatus, PaymentMode
from app.domain.errors import ConflictError, NotFoundError, RuleViolationError
from app.domain.orders import can_change_status
from app.repositories.audit import AuditRepository
from app.repositories.orders import OrderRepository, OrderRow, OrderScope
from app.services.billing import BillingService

# Plain explanations when an order is no longer waiting for approval.
_ALREADY_DECIDED = {
    OrderStatus.PAID: "This order is already paid.",
    OrderStatus.REJECTED: "This order was already rejected.",
    OrderStatus.CANCELLED: "The customer cancelled this order.",
}
_UNRESTRICTED_SCOPE = OrderScope()


class ApprovalService:
    def __init__(
        self,
        session: Session,
        orders: OrderRepository,
        billing: BillingService,
        audit: AuditRepository,
    ) -> None:
        self._session = session
        self._orders = orders
        self._billing = billing
        self._audit = audit

    def approve_order(self, admin: CurrentUser, order_id: uuid.UUID) -> tuple[OrderRow, str]:
        """The offline payment arrived: PAID, with invoice and commission, in one transaction."""
        order = self._lock_offline_order(order_id, OrderStatus.PAID)
        invoice = self._billing.mark_order_paid(order, actor_id=admin.id)
        self._session.commit()
        return self._get_order_row(order_id), invoice.number

    def reject_order(self, admin: CurrentUser, order_id: uuid.UUID, reason: str | None) -> OrderRow:
        """The payment never arrived: REJECTED. No invoice, no commission."""
        order = self._lock_offline_order(order_id, OrderStatus.REJECTED)
        previous_status = order.status
        order.status = OrderStatus.REJECTED
        self._audit.record_action(
            admin.id, AuditAction.ORDER_REJECTED, "order", order.id, {"from": previous_status, "reason": reason}
        )
        self._session.commit()
        return self._get_order_row(order_id)

    def _lock_offline_order(self, order_id: uuid.UUID, new_status: OrderStatus) -> Order:
        # Locked until commit: a customer cancelling at the same moment waits, and
        # whichever comes second sees the other's result.
        order = self._orders.get_order_for_update(order_id, _UNRESTRICTED_SCOPE)
        if order is None:
            raise NotFoundError("ORDER_NOT_FOUND", "Order does not exist")
        if order.payment_mode != PaymentMode.OFFLINE:
            # The state machine allows PENDING_PAYMENT -> PAID, so without this check an
            # admin could mark an online order paid without the gateway ever seeing money.
            raise RuleViolationError(
                "ONLINE_ORDER", "Online orders are paid through the payment gateway, not approved."
            )
        current_status = OrderStatus(order.status)
        if not can_change_status(current_status, new_status):
            raise ConflictError(
                "INVALID_STATUS_CHANGE",
                _ALREADY_DECIDED.get(current_status, f"An order that is {current_status.value} cannot be changed."),
            )
        return order

    def _get_order_row(self, order_id: uuid.UUID) -> OrderRow:
        order_row = self._orders.get_order(order_id, _UNRESTRICTED_SCOPE)
        assert order_row is not None  # just saved in this request
        return order_row
