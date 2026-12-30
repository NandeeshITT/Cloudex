import pytest
from pydantic import ValidationError

from app.domain.enums import PaymentMode
from app.schemas.products import ProductCreate, ProductUpdate


def build_valid_product(**changes: object) -> dict[str, object]:
    data: dict[str, object] = {
        "name": "Cloud Backup",
        "price_paise": 499_900,
        "payment_modes": ["ONLINE"],
    }
    return data | changes


def test_valid_product_is_accepted_and_name_trimmed() -> None:
    product = ProductCreate.model_validate(build_valid_product(name="  Cloud Backup  "))

    assert product.name == "Cloud Backup"
    assert product.payment_modes == [PaymentMode.ONLINE]


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "   "},
        {"name": "x" * 201},
        {"price_paise": 99},
        {"price_paise": 1_000_000_001},
        {"price_paise": 4999.5},
        {"payment_modes": []},
        {"payment_modes": ["CASH"]},
        {"payment_modes": ["ONLINE", "ONLINE"]},
    ],
    ids=[
        "blank name",
        "name too long",
        "price below Rs 1",
        "price above Rs 1 crore",
        "price with decimals",
        "no payment mode",
        "unknown payment mode",
        "repeated payment mode",
    ],
)
def test_invalid_product_is_rejected(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ProductCreate.model_validate(build_valid_product(**changes))


def test_update_keeps_only_sent_fields() -> None:
    product_update = ProductUpdate.model_validate({"price_paise": 599_900})

    assert product_update.model_fields_set == {"price_paise"}


@pytest.mark.parametrize("body", [{}, {"name": None}], ids=["empty", "null name"])
def test_update_needs_a_real_change(body: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ProductUpdate.model_validate(body)
