"""Payment callback and fake-gateway requests and responses."""

import uuid
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field

from app.domain.enums import OrderStatus, PaymentEventStatus


class PaymentCallback(BaseModel):
    """What the gateway sends us."""

    event_id: Annotated[str, Field(min_length=1, max_length=100)]
    payment_reference: Annotated[str, Field(min_length=1, max_length=100)]
    status: PaymentEventStatus


class CallbackOutcome(StrEnum):
    PROCESSED = "PROCESSED"  # the order was updated
    DUPLICATE = "DUPLICATE"  # this event was handled before; nothing changed
    IGNORED = "IGNORED"  # recorded, but the order was already finished


class CallbackResult(BaseModel):
    result: CallbackOutcome
    order_id: uuid.UUID
    order_status: OrderStatus
    invoice_number: str | None


class FakePayRequest(BaseModel):
    """Ask the fake gateway to finish paying one of your orders."""

    order_id: uuid.UUID
    outcome: PaymentEventStatus  # SUCCEEDED or FAILED: you choose, for demos and tests
