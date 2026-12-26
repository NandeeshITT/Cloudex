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
_ADMIN_SEES_ALL = OrderScope()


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

    def approve(self, admin: CurrentUser, order_id: uuid.UUID) -> tuple[OrderRow, str]:
        """The offline payment arrived: PAID, with invoice and commission, in one transaction."""
        order = self._locked_offline_order(order_id, OrderStatus.PAID)
        invoice = self._billing.mark_paid(order, actor_id=admin.id)
        self._session.commit()
        return self._row(order_id), invoice.number

    def reject(self, admin: CurrentUser, order_id: uuid.UUID, reason: str | None) -> OrderRow:
        """The payment never arrived: REJECTED. No invoice, no commission."""
        order = self._locked_offline_order(order_id, OrderStatus.REJECTED)
        previous = order.status
        order.status = OrderStatus.REJECTED
        self._audit.record(
            admin.id, AuditAction.ORDER_REJECTED, "order", order.id, {"from": previous, "reason": reason}
        )
        self._session.commit()
        return self._row(order_id)

    def _locked_offline_order(self, order_id: uuid.UUID, new: OrderStatus) -> Order:
        # Locked until commit: a customer cancelling at the same moment waits, and
        # whichever comes second sees the other's result.
        order = self._orders.get_for_update(order_id, _ADMIN_SEES_ALL)
        if order is None:
            raise NotFoundError("ORDER_NOT_FOUND", "Order does not exist")
        if order.payment_mode != PaymentMode.OFFLINE:
            # The state machine allows PENDING_PAYMENT -> PAID, so without this check an
            # admin could mark an online order paid without the gateway ever seeing money.
            raise RuleViolationError(
                "ONLINE_ORDER", "Online orders are paid through the payment gateway, not approved."
            )
        current = OrderStatus(order.status)
        if not can_change_status(current, new):
            raise ConflictError(
                "INVALID_STATUS_CHANGE",
                _ALREADY_DECIDED.get(current, f"An order that is {current.value} cannot be changed."),
            )
        return order

    def _row(self, order_id: uuid.UUID) -> OrderRow:
        row = self._orders.get(order_id, _ADMIN_SEES_ALL)
        assert row is not None  # just saved in this request
        return row
