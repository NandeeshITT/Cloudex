"""Order endpoints."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.adapters.payment_gateway import SimulatedPaymentGateway, PaymentGateway
from app.adapters.security import CurrentUser
from app.api.dependencies import AdminDep, BillingDep, CurrentUserDep, SessionDep, require_role
from app.domain.enums import OrderStatus, Role
from app.domain.numbering import format_order_number
from app.repositories.audit import SqlAuditRepository
from app.repositories.orders import OrderRow, SqlOrderRepository
from app.repositories.partners import SqlCustomerRepository, SqlPartnerRepository
from app.repositories.products import SqlProductRepository
from app.schemas.orders import (
    OrderApprovedOut,
    OrderCreate,
    OrderLineOut,
    OrderOut,
    OrderSummaryOut,
    RejectRequest,
)
from app.services.approvals import ApprovalService
from app.services.orders import OrderService

router = APIRouter(prefix="/api/orders", tags=["orders"])

CustomerDep = Annotated[CurrentUser, Depends(require_role(Role.CUSTOMER))]


def get_payment_gateway() -> PaymentGateway:
    return SimulatedPaymentGateway()


def _build_order_service(
    session: SessionDep, gateway: Annotated[PaymentGateway, Depends(get_payment_gateway)]
) -> OrderService:
    return OrderService(
        session,
        SqlOrderRepository(session),
        SqlProductRepository(session),
        SqlCustomerRepository(session),
        SqlPartnerRepository(session),
        gateway,
        SqlAuditRepository(session),
    )


ServiceDep = Annotated[OrderService, Depends(_build_order_service)]


def _build_order_summary(order_row: OrderRow) -> OrderSummaryOut:
    order = order_row.order
    return OrderSummaryOut(
        id=order.id,
        number=format_order_number(order.number),
        status=order.status,
        payment_mode=order.payment_mode,
        total_paise=order.total_paise,
        customer_name=order_row.customer_name,
        partner_name=order_row.partner_name,
        created_at=order.created_at,
    )


def _build_order_details(order_row: OrderRow) -> OrderOut:
    order = order_row.order
    return OrderOut(
        **_build_order_summary(order_row).model_dump(),
        payment_reference=order.payment_reference,
        updated_at=order.updated_at,
        items=[
            OrderLineOut(
                product_id=item.product_id,
                product_name=item.product_name,
                unit_price_paise=item.unit_price_paise,
                quantity=item.quantity,
                line_total_paise=item.unit_price_paise * item.quantity,
            )
            for item in order.items
        ],
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def place_order(
    body: OrderCreate, customer: CustomerDep, service: ServiceDep, response: Response
) -> OrderOut:
    placed_order = service.place_order(customer, body)
    if not placed_order.created:
        response.status_code = status.HTTP_200_OK  # a retry: the original order
    return _build_order_details(placed_order.row)


@router.get("")
def list_orders(
    user: CurrentUserDep,
    service: ServiceDep,
    status_filter: Annotated[OrderStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[OrderSummaryOut]:
    return [_build_order_summary(order_row) for order_row in service.list_orders(user, status_filter, limit, offset)]


@router.get("/{order_id}")
def get_order(order_id: uuid.UUID, user: CurrentUserDep, service: ServiceDep) -> OrderOut:
    return _build_order_details(service.get_order(user, order_id))


@router.post("/{order_id}/cancel")
def cancel_order(order_id: uuid.UUID, customer: CustomerDep, service: ServiceDep) -> OrderOut:
    return _build_order_details(service.cancel_order(customer, order_id))


def _build_approval_service(session: SessionDep, billing: BillingDep) -> ApprovalService:
    return ApprovalService(session, SqlOrderRepository(session), billing, SqlAuditRepository(session))


ApprovalsDep = Annotated[ApprovalService, Depends(_build_approval_service)]


@router.post("/{order_id}/approve")
def approve_order(order_id: uuid.UUID, admin: AdminDep, approvals: ApprovalsDep) -> OrderApprovedOut:
    """Offline payment received: the order is paid and invoiced."""
    order_row, invoice_number = approvals.approve_order(admin, order_id)
    return OrderApprovedOut(**_build_order_details(order_row).model_dump(), invoice_number=invoice_number)


@router.post("/{order_id}/reject")
def reject_order(
    order_id: uuid.UUID,
    admin: AdminDep,
    approvals: ApprovalsDep,
    body: RejectRequest | None = None,
) -> OrderOut:
    """Offline payment not received: the order is rejected, with an optional reason."""
    return _build_order_details(approvals.reject_order(admin, order_id, body.reason if body else None))
