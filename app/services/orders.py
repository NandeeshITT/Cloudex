"""Placing, viewing and cancelling orders."""

import uuid
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.adapters.payment_gateway import PaymentGateway
from app.adapters.security import CurrentUser
from app.db.errors import get_broken_constraint_name
from app.db.models import Order, OrderItem, Product
from app.domain.enums import AuditAction, OrderStatus, PaymentMode
from app.domain.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RuleViolationError,
)
from app.domain.orders import (
    MAX_QUANTITY,
    can_change_status,
    combine_order_lines,
    find_common_payment_modes,
    get_starting_status,
)
from app.repositories.audit import AuditRepository
from app.repositories.orders import OrderRepository, OrderRow, OrderScope
from app.repositories.partners import CustomerRepository, PartnerRepository
from app.repositories.products import ProductRepository
from app.schemas.orders import OrderCreate
from app.services.scope import get_order_scope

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


def _build_order_not_found_error() -> NotFoundError:
    return NotFoundError("ORDER_NOT_FOUND", "Order does not exist")


def _get_payment_modes(product: Product) -> set[PaymentMode]:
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

    def place_order(self, actor: CurrentUser, data: OrderCreate) -> PlacedOrder:
        customer = self._customers.get_customer_by_user(actor.id)
        if customer is None:
            raise PermissionDeniedError("FORBIDDEN", "No customer record for this account")

        # A retry of an order we already have: give back the original.
        existing_order = self._orders.find_order_by_client_id(customer.id, data.client_order_id)
        if existing_order is not None:
            return self._build_placed_order(existing_order.id, actor, created=False)

        quantities = combine_order_lines((line.product_id, line.quantity) for line in data.items)
        products = self._get_orderable_products(list(quantities))
        for product_id, quantity in quantities.items():
            if quantity > MAX_QUANTITY:
                raise RuleViolationError(
                    "QUANTITY_TOO_HIGH",
                    f"Quantity for {products[product_id].name} is {quantity}; "
                    f"the maximum is {MAX_QUANTITY}",
                )
        self._check_payment_mode([products[product_id] for product_id in quantities], data.payment_mode)

        # Copy each product's name and price now: later edits never change this order.
        items = [
            OrderItem(
                product_id=product_id,
                product_name=products[product_id].name,
                unit_price_paise=products[product_id].price_paise,
                quantity=quantity,
            )
            for product_id, quantity in quantities.items()
        ]
        total_paise = sum(item.unit_price_paise * item.quantity for item in items)
        status = get_starting_status(data.payment_mode)
        order = Order(
            id=uuid.uuid4(),
            customer_id=customer.id,
            partner_id=customer.partner_id,  # copied: commission goes to today's partner
            client_order_id=data.client_order_id,
            payment_mode=data.payment_mode,
            status=status,
            total_paise=total_paise,
            items=items,
        )
        if data.payment_mode is PaymentMode.ONLINE:
            # The fake gateway answers instantly. With a real one, this call would
            # happen outside the transaction (see the outbox idea in the spec).
            order.payment_reference = self._gateway.create_payment(order.id, total_paise)

        self._orders.add_order(order)
        self._audit.record_action(
            actor.id,
            AuditAction.ORDER_PLACED,
            "order",
            order.id,
            {"status": status, "payment_mode": data.payment_mode, "total_paise": total_paise},
        )
        try:
            self._session.commit()
        except IntegrityError as error:
            self._session.rollback()
            if get_broken_constraint_name(error) != UNIQUE_CLIENT_ORDER:
                raise
            # The same order was sent twice at the same moment, and the other
            # request saved it first: return that one.
            existing_order = self._orders.find_order_by_client_id(customer.id, data.client_order_id)
            assert existing_order is not None
            return self._build_placed_order(existing_order.id, actor, created=False)
        return self._build_placed_order(order.id, actor, created=True)

    def _get_orderable_products(self, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, Product]:
        products = self._products.get_products_by_id(product_ids)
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
    def _check_payment_mode(products: list[Product], chosen_mode: PaymentMode) -> None:
        common_modes = find_common_payment_modes(_get_payment_modes(product) for product in products)
        if not common_modes:
            raise RuleViolationError(
                "NO_COMMON_PAYMENT_MODE",
                "These products have no payment mode in common. Place separate orders.",
            )
        if chosen_mode not in common_modes:
            blocked_product_names = ", ".join(
                product.name for product in products if chosen_mode not in _get_payment_modes(product)
            )
            raise RuleViolationError(
                "PAYMENT_MODE_NOT_ALLOWED",
                f"{chosen_mode.value.title()} payment is not available for: {blocked_product_names}",
            )

    # --- viewing ---

    def list_orders(
        self, actor: CurrentUser, status: OrderStatus | None, limit: int, offset: int
    ) -> list[OrderRow]:
        return self._orders.list_orders(self._get_scope(actor), status, limit, offset)

    def get_order(self, actor: CurrentUser, order_id: uuid.UUID) -> OrderRow:
        order_row = self._orders.get_order(order_id, self._get_scope(actor))
        if order_row is None:
            raise _build_order_not_found_error()  # also when it exists but isn't theirs: 404, not 403
        return order_row

    # --- cancelling ---

    def cancel_order(self, actor: CurrentUser, order_id: uuid.UUID) -> OrderRow:
        """A customer cancels their own unpaid order."""
        order = self._orders.get_order_for_update(order_id, self._get_scope(actor))
        if order is None:
            raise _build_order_not_found_error()
        current_status = OrderStatus(order.status)
        if not can_change_status(current_status, OrderStatus.CANCELLED):
            raise ConflictError(
                "INVALID_STATUS_CHANGE",
                _CANNOT_CANCEL.get(current_status, f"An order that is {current_status.value} cannot be cancelled."),
            )
        order.status = OrderStatus.CANCELLED
        self._audit.record_action(
            actor.id, AuditAction.ORDER_CANCELLED, "order", order.id, {"from": current_status}
        )
        self._session.commit()
        return self.get_order(actor, order_id)

    # --- helpers ---

    def _get_scope(self, actor: CurrentUser) -> OrderScope:
        return get_order_scope(actor, self._customers, self._partners)

    def _build_placed_order(self, order_id: uuid.UUID, actor: CurrentUser, created: bool) -> PlacedOrder:
        return PlacedOrder(row=self.get_order(actor, order_id), created=created)
