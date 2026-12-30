"""Payment gateway: the interface, and a simulated one for Phase 1.

A real gateway would be another class with the same create_payment method,
so the order code would not change.
"""

import uuid
from typing import Protocol


class PaymentGateway(Protocol):
    def create_payment(self, order_id: uuid.UUID, amount_paise: int) -> str:
        """Ask the gateway to expect a payment; returns its reference."""
        ...


class SimulatedPaymentGateway:
    """Hands out references without contacting anyone.

    The payments feature adds the other half: a simulated "payment succeeded"
    callback that marks the order paid.
    """

    def create_payment(self, order_id: uuid.UUID, amount_paise: int) -> str:
        return f"pay_{uuid.uuid4().hex[:24]}"
