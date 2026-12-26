"""Placing, viewing and cancelling orders."""

import uuid
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.adapters.payment_gateway import PaymentGateway
from app.adapters.security import CurrentUser
from app.db.errors import broken_constraint
from app.db.models import Order, OrderItem, Product
from app.domain.enums import AuditAction, OrderStatus, PaymentMode, Role
from app.domain.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RuleViolationError,
)
from app.domain.orders import (
    MAX_QUANTITY,
    can_change_status,
    combine_lines,
    common_payment_modes,
    starting_status,
)
from app.repositories.audit import AuditRepository
from app.repositories.orders import OrderRepository, OrderRow, OrderScope
from app.repositories.partners import CustomerRepository, PartnerRepository
from app.repositories.products import ProductRepository
from app.schemas.orders import OrderCreate

UNIQUE_CLIENT_ORDER = "uq_orders_customer_id_client_order_id"


@dataclass(frozen=True)
class PlacedOrder:
    row: OrderRow
    created: bool  # False: a retry, and this is the original order


# Plain explanations for customers when a cancel is refused. The rule itself
# stays in the state machine; this only chooses the words.
_CANNOT_CANCEL = {
    OrderStatus.CANCELLED: "This order is already cancelled.",
    OrderStatus.PAID: "This order is paid and can no longer be cancelled.",
    OrderStatus.FAILED: "This order's payment failed, so there is nothing to cancel.",
    OrderStatus.REJECTED: "This order was rejected by Admin, so there is nothing to cancel.",
}


def _not_found() -> NotFoundError:
    return NotFoundError("ORDER_NOT_FOUND", "Order does not exist")


def _modes(product: Product) -> set[PaymentMode]:
    modes = {PaymentMode.ONLINE} if product.allows_online else set()
    if product.allows_offline:
        modes.add(PaymentMode.OFFLINE)
    return modes


class OrderService:
    def __init__(
        self,
        session: Session,
        orders: OrderRepository,
        products: ProductRepository,
        customers: CustomerRepository,
        partners: PartnerRepository,
        gateway: PaymentGateway,
        audit: AuditRepository,
    ) -> None:
        self._session = session
        self._orders = orders
        self._products = products
        self._customers = customers
        self._partners = partners
        self._gateway = gateway
        self._audit = audit

    # --- placing ---

    def place(self, actor: CurrentUser, data: OrderCreate) -> PlacedOrder:
        customer = self._customers.get_by_user(actor.id)
        if customer is None:
            raise PermissionDeniedError("FORBIDDEN", "No customer record for this account")

        # A retry of an order we already have: give back the original.
        existing = self._orders.find_by_client_id(customer.id, data.client_order_id)
        if existing is not None:
            return self._placed(existing.id, actor, created=False)

        quantities = combine_lines((line.product_id, line.quantity) for line in data.items)
        products = self._orderable_products(list(quantities))
        for product_id, quantity in quantities.items():
            if quantity > MAX_QUANTITY:
                raise RuleViolationError(
                    "QUANTITY_TOO_HIGH",
                    f"Quantity for {products[product_id].name} is {quantity}; "
                    f"the maximum is {MAX_QUANTITY}",
                )
        self._check_payment_mode([products[pid] for pid in quantities], data.payment_mode)

        # Copy each product's name and price now: later edits never change this order.
        items = [
            OrderItem(
                product_id=pid,
                product_name=products[pid].name,
                unit_price_paise=products[pid].price_paise,
                quantity=quantity,
            )
            for pid, quantity in quantities.items()
        ]
        total = sum(item.unit_price_paise * item.quantity for item in items)
        status = starting_status(data.payment_mode)
        order = Order(
            id=uuid.uuid4(),
            customer_id=customer.id,
            partner_id=customer.partner_id,  # copied: commission goes to today's partner
            client_order_id=data.client_order_id,
            payment_mode=data.payment_mode,
            status=status,
            total_paise=total,
            items=items,
        )
        if data.payment_mode is PaymentMode.ONLINE:
            # The fake gateway answers instantly. With a real one, this call would
            # happen outside the transaction (see the outbox idea in the spec).
            order.payment_reference = self._gateway.create_payment(order.id, total)

        self._orders.add(order)
        self._audit.record(
            actor.id,
            AuditAction.ORDER_PLACED,
            "order",
            order.id,
            {"status": status, "payment_mode": data.payment_mode, "total_paise": total},
        )
        try:
            self._session.commit()
        except IntegrityError as error:
            self._session.rollback()
            if broken_constraint(error) != UNIQUE_CLIENT_ORDER:
                raise
            # The same order was sent twice at the same moment, and the other
            # request saved it first: return that one.
            existing = self._orders.find_by_client_id(customer.id, data.client_order_id)
            assert existing is not None
            return self._placed(existing.id, actor, created=False)
        return self._placed(order.id, actor, created=True)

    def _orderable_products(self, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, Product]:
        products = self._products.get_many(product_ids)
        for product_id in product_ids:
            product = products.get(product_id)
            if product is None:
                raise NotFoundError("PRODUCT_NOT_FOUND", f"Product {product_id} does not exist")
            if product.is_archived:
                raise RuleViolationError(
                    "PRODUCT_ARCHIVED", f"{product.name} is no longer sold"
                )
        return products

    @staticmethod
    def _check_payment_mode(products: list[Product], chosen: PaymentMode) -> None:
        allowed = common_payment_modes(_modes(p) for p in products)
        if not allowed:
            raise RuleViolationError(
                "NO_COMMON_PAYMENT_MODE",
                "These products have no payment mode in common. Place separate orders.",
            )
        if chosen not in allowed:
            blocked = ", ".join(p.name for p in products if chosen not in _modes(p))
            raise RuleViolationError(
                "PAYMENT_MODE_NOT_ALLOWED",
                f"{chosen.value.title()} payment is not available for: {blocked}",
            )

    # --- viewing ---

    def list(
        self, actor: CurrentUser, status: OrderStatus | None, limit: int, offset: int
    ) -> list[OrderRow]:
        return self._orders.list(self._scope(actor), status, limit, offset)

    def get(self, actor: CurrentUser, order_id: uuid.UUID) -> OrderRow:
        row = self._orders.get(order_id, self._scope(actor))
        if row is None:
            raise _not_found()  # also when it exists but isn't theirs: 404, not 403
        return row

    # --- cancelling ---

    def cancel(self, actor: CurrentUser, order_id: uuid.UUID) -> OrderRow:
        """A customer cancels their own unpaid order."""
        order = self._orders.get_for_update(order_id, self._scope(actor))
        if order is None:
            raise _not_found()
        current = OrderStatus(order.status)
        if not can_change_status(current, OrderStatus.CANCELLED):
            raise ConflictError(
                "INVALID_STATUS_CHANGE",
                _CANNOT_CANCEL.get(current, f"An order that is {current.value} cannot be cancelled."),
            )
        order.status = OrderStatus.CANCELLED
        self._audit.record(
            actor.id, AuditAction.ORDER_CANCELLED, "order", order.id, {"from": current}
        )
        self._session.commit()
        return self.get(actor, order_id)

    # --- helpers ---

    def _scope(self, actor: CurrentUser) -> OrderScope:
        """What this caller may see, decided only by their token."""
        if actor.role is Role.ADMIN:
            return OrderScope()
        if actor.role is Role.PARTNER:
            partner = self._partners.get_by_user(actor.id)
            if partner is None:
                raise PermissionDeniedError("FORBIDDEN", "No partner record for this account")
            return OrderScope(partner_id=partner.id)
        customer = self._customers.get_by_user(actor.id)
        if customer is None:
            raise PermissionDeniedError("FORBIDDEN", "No customer record for this account")
        return OrderScope(customer_id=customer.id)

    def _placed(self, order_id: uuid.UUID, actor: CurrentUser, created: bool) -> PlacedOrder:
        return PlacedOrder(row=self.get(actor, order_id), created=created)
