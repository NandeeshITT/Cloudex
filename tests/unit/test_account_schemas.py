import pytest
from pydantic import ValidationError

from app.schemas.accounts import CustomerCreate, PartnerCreate


def build_partner(**changes: object) -> dict[str, object]:
    data: dict[str, object] = {
        "email": "north@example.com",
        "full_name": "North Resellers",
        "password": "Password123",
        "commission_bps": 1000,
        "address": "5 Residency Road, Bengaluru",
    }
    return data | changes


def test_email_is_trimmed_and_lowercased() -> None:
    assert PartnerCreate.model_validate(build_partner(email="  North@Example.COM ")).email == (
        "north@example.com"
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"email": "north.example.com"},
        {"email": "north@example"},
        {"email": "no rth@example.com"},
        {"full_name": "  "},
        {"password": "short"},
        {"commission_bps": -1},
        {"commission_bps": 10_001},
        {"address": "   "},
        {"address": None},
    ],
    ids=[
        "email without @",
        "email without dot after @",
        "email with space",
        "blank name",
        "password under 8 characters",
        "negative commission",
        "commission over 100%",
        "blank address",
        "missing address",
    ],
)
def test_invalid_partner_is_rejected(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        PartnerCreate.model_validate(build_partner(**changes))


def test_commission_limits_are_allowed() -> None:
    assert PartnerCreate.model_validate(build_partner(commission_bps=0)).commission_bps == 0
    assert PartnerCreate.model_validate(build_partner(commission_bps=10_000)).commission_bps == 10_000


def test_customer_needs_an_address_and_partner_is_optional() -> None:
    customer_data = {"email": "ravi@example.com", "full_name": "Ravi", "password": "Password123"}

    with pytest.raises(ValidationError):
        CustomerCreate.model_validate(customer_data | {"billing_address": " "})
    assert CustomerCreate.model_validate(customer_data | {"billing_address": "12 MG Road"}).partner_id is None
