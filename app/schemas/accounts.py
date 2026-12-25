"""Requests and responses for partners and customers.

Creating either one also creates its login account (a users row).
"""

import re
import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

# One "@", something before it, and a dot somewhere after it. Deliberately simple:
# the only real proof an address works is sending mail to it, which Phase 1 doesn't do.
_EMAIL_SHAPE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _check_email(value: str) -> str:
    if not _EMAIL_SHAPE.match(value):
        raise ValueError("must be an email address like name@example.com")
    return value


Email = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, max_length=254),
    AfterValidator(_check_email),
]
FullName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Password = Annotated[str, Field(min_length=8, max_length=128)]
CommissionBps = Annotated[int, Field(ge=0, le=10_000)]  # 0% to 100%
Address = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class NewAccount(BaseModel):
    email: Email
    full_name: FullName
    password: Password


class PartnerCreate(NewAccount):
    commission_bps: CommissionBps
    address: Address


class CommissionUpdate(BaseModel):
    commission_bps: CommissionBps


class PartnerOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    commission_bps: int
    address: str
    customer_count: int
    created_at: datetime


class CustomerCreate(NewAccount):
    billing_address: Address
    # Only admins may set this; a partner's customers always belong to that partner.
    partner_id: uuid.UUID | None = None


class CustomerOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    billing_address: str
    partner_id: uuid.UUID | None
    partner_name: str | None  # None means a direct customer of the admin
    created_at: datetime
