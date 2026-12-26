"""Order requests and responses."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field

from app.domain.enums import OrderStatus, PaymentMode
from app.domain.orders import MAX_LINES, MAX_QUANTITY


class OrderLineIn(BaseModel):
    product_id: uuid.UUID
    quantity: Annotated[int, Field(ge=1, le=MAX_QUANTITY)]


class OrderCreate(BaseModel):
    # Made by the client once per order; sending it again returns the same order.
    client_order_id: uuid.UUID
    payment_mode: PaymentMode
    items: Annotated[list[OrderLineIn], Field(min_length=1, max_length=MAX_LINES)]


class OrderLineOut(BaseModel):
    product_id: uuid.UUID
    product_name: str
    unit_price_paise: int
    quantity: int
    line_total_paise: int


class OrderSummaryOut(BaseModel):
    """One order in a list (no lines)."""

    id: uuid.UUID
    number: str  # e.g. ORD/000123
    status: OrderStatus
    payment_mode: PaymentMode
    total_paise: int
    customer_name: str
    partner_name: str | None
    created_at: datetime


class OrderOut(OrderSummaryOut):
    """One order with its lines."""

    payment_reference: str | None
    updated_at: datetime
    items: list[OrderLineOut]
