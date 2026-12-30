"""Payment callbacks from the gateway, and the simulated gateway that sends them.

A gateway may deliver the same "payment succeeded" event more than once, even at
the same moment. Each event must change the order at most once: one invoice,
one commission entry, however many times it arrives.
"""

import json
import uuid

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.adapters.security import CurrentUser
from app.adapters.signing import is_valid_signature, create_signature
from app.db.errors import get_broken_constraint_name
from app.db.models import Order, PaymentEvent
from app.domain.enums import AuditAction, OrderStatus, PaymentEventStatus, PaymentMode
from app.domain.errors import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    RuleViolationError,
)
from app.repositories.audit import AuditRepository
from app.repositories.orders import OrderRepository
from app.repositories.payments import PaymentEventRepository
from app.repositories.partners import CustomerRepository, PartnerRepository
from app.schemas.payments import CallbackOutcome, CallbackResult, PaymentCallback
from app.services.billing import BillingService
from app.services.scope import get_order_scope

UNIQUE_EVENT = "uq_payment_events_event_id"


class PaymentService:
    def __init__(
        self,
        session: Session,
        orders: OrderRepository,
        events: PaymentEventRepository,
        billing: BillingService,
        audit: AuditRepository,
        webhook_secret: str,
    ) -> None:
        self._session = session
        self._orders = orders
        self._events = events
        self._billing = billing
        self._audit = audit
        self._secret = webhook_secret

    def handle_callback(self, raw_body: bytes, signature: str | None) -> CallbackResult:
        # 1. Only the gateway knows the secret: anything else is refused untouched.
        if not is_valid_signature(raw_body, signature, self._secret):
            raise AuthenticationError("INVALID_SIGNATURE", "The payment signature is not valid")
        try:
            event = PaymentCallback.model_validate_json(raw_body)
        except ValidationError as error:
            raise RuleViolationError("INVALID_EVENT", "The payment event is not valid") from error

        # 2. Lock the order. A second delivery of this event waits here until we commit...
        order = self._orders.get_order_by_payment_reference_for_update(event.payment_reference)
        if order is None:
            raise NotFoundError("PAYMENT_NOT_FOUND", "No order has this payment reference")

        # 3. ...so by the time it gets here, it can see this event was already handled.
        if self._events.has_event(event.event_id):
            return self._build_callback_result(CallbackOutcome.DUPLICATE, order)

        self._events.add_event(
            PaymentEvent(event_id=event.event_id, order_id=order.id, status=event.status)
        )
        outcome, invoice_number = self._apply_event(event, order)
        try:
            self._session.commit()
        except IntegrityError as error:
            # 4. The database's unique rule on event_id: the last line of defence.
            self._session.rollback()
            if get_broken_constraint_name(error) != UNIQUE_EVENT:
                raise
            order = self._orders.get_order_by_payment_reference_for_update(event.payment_reference)
            assert order is not None
            return self._build_callback_result(CallbackOutcome.DUPLICATE, order)
        return self._build_callback_result(outcome, order, invoice_number)

    def _apply_event(self, event: PaymentCallback, order: Order) -> tuple[CallbackOutcome, str | None]:
        """Change the order for a new event. Only orders waiting for payment change."""
        if order.status != OrderStatus.PENDING_PAYMENT:
            # Already paid, failed or cancelled (e.g. cancelled while paying). Keep the
            # record so an admin can follow up; a real system would refund here.
            self._audit.record_action(
                None,
                AuditAction.PAYMENT_IGNORED,
                "order",
                order.id,
                {"event_id": event.event_id, "event_status": event.status, "order_status": order.status},
            )
            return CallbackOutcome.IGNORED, None
        if event.status is PaymentEventStatus.SUCCEEDED:
            invoice = self._billing.mark_order_paid(order, actor_id=None)
            return CallbackOutcome.PROCESSED, invoice.number
        order.status = OrderStatus.FAILED
        self._audit.record_action(
            None,
            AuditAction.ORDER_PAYMENT_FAILED,
            "order",
            order.id,
            {"event_id": event.event_id, "from": OrderStatus.PENDING_PAYMENT},
        )
        return CallbackOutcome.PROCESSED, None

    def _build_callback_result(
        self, outcome: CallbackOutcome, order: Order, invoice_number: str | None = None
    ) -> CallbackResult:
        return CallbackResult(
            result=outcome,
            order_id=order.id,
            order_status=OrderStatus(order.status),
            invoice_number=invoice_number,
        )


class SimulatedGatewayService:
    """Stands in for a real gateway: builds a signed event and sends it through
    exactly the same checks as a real callback."""

    def __init__(
        self,
        orders: OrderRepository,
        customers: CustomerRepository,
        partners: PartnerRepository,
        payments: PaymentService,
        webhook_secret: str,
    ) -> None:
        self._orders = orders
        self._customers = customers
        self._partners = partners
        self._payments = payments
        self._secret = webhook_secret

    def simulate_payment(self, actor: CurrentUser, order_id: uuid.UUID, outcome: PaymentEventStatus) -> CallbackResult:
        order_row = self._orders.get_order(order_id, get_order_scope(actor, self._customers, self._partners))
        if order_row is None:
            raise NotFoundError("ORDER_NOT_FOUND", "Order does not exist")
        order = order_row.order
        if order.payment_mode != PaymentMode.ONLINE or order.payment_reference is None:
            raise RuleViolationError(
                "NOT_AN_ONLINE_ORDER", "This order is paid offline; the admin approves it"
            )
        if order.status != OrderStatus.PENDING_PAYMENT:
            raise ConflictError("NOT_WAITING_FOR_PAYMENT", "This order is not waiting for payment")

        body = json.dumps(
            {
                "event_id": f"evt_{uuid.uuid4().hex}",
                "payment_reference": order.payment_reference,
                "status": outcome,
            }
        ).encode()
        return self._payments.handle_callback(body, create_signature(body, self._secret))
