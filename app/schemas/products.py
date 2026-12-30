"""Product requests and responses.

The API shows payment modes as a list; the database stores two booleans.
"""

import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.db.models import Product
from app.domain.enums import PaymentMode

ProductName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
# From Rs 1 to Rs 1 crore.
PricePaise = Annotated[int, Field(ge=100, le=1_000_000_000)]
PaymentModes = Annotated[list[PaymentMode], Field(min_length=1, max_length=2)]


def _check_no_repeated_modes(modes: list[PaymentMode] | None) -> None:
    if modes is not None and len(set(modes)) != len(modes):
        raise ValueError("payment_modes must not repeat a mode")


class ProductCreate(BaseModel):
    name: ProductName
    price_paise: PricePaise
    payment_modes: PaymentModes

    @model_validator(mode="after")
    def check_modes(self) -> Self:
        _check_no_repeated_modes(self.payment_modes)
        return self


class ProductUpdate(BaseModel):
    """Only the fields sent are changed."""

    name: ProductName | None = None
    price_paise: PricePaise | None = None
    payment_modes: PaymentModes | None = None

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("send at least one field to change")
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        _check_no_repeated_modes(self.payment_modes)
        return self


class ProductOut(BaseModel):
    id: uuid.UUID
    name: str
    price_paise: int
    payment_modes: list[PaymentMode]
    is_archived: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, product: Product) -> "ProductOut":
        modes = [PaymentMode.ONLINE] if product.allows_online else []
        if product.allows_offline:
            modes.append(PaymentMode.OFFLINE)
        return cls(
            id=product.id,
            name=product.name,
            price_paise=product.price_paise,
            payment_modes=modes,
            is_archived=product.is_archived,
            created_at=product.created_at,
            updated_at=product.updated_at,
        )
