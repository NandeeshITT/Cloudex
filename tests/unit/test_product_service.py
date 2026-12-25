"""How the product service reacts when the database refuses a save."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.models import Product
from app.domain.errors import ConflictError
from app.schemas.products import ProductCreate
from app.services.products import ACTIVE_NAME_INDEX, ProductService


def integrity_error(constraint: str) -> IntegrityError:
    driver_error = SimpleNamespace(diag=SimpleNamespace(constraint_name=constraint))
    return IntegrityError("INSERT ...", {}, driver_error)  # type: ignore[arg-type]


class FailingSession:
    """Pretends the database broke the given rule on commit."""

    def __init__(self, constraint: str) -> None:
        self.error = integrity_error(constraint)
        self.rolled_back = False

    def commit(self) -> None:
        raise self.error

    def rollback(self) -> None:
        self.rolled_back = True


class EmptyRepository:
    def add(self, product: Product) -> None: ...

    def get(self, product_id: uuid.UUID) -> Product | None:
        return None

    def list(self, include_archived: bool) -> list[Product]:
        return []

    def active_name_taken(self, name: str, except_id: uuid.UUID | None = None) -> bool:
        return False


NEW_PRODUCT = ProductCreate(name="VPN", price_paise=100, payment_modes=["ONLINE"])


def test_name_index_clash_becomes_a_clear_conflict() -> None:
    session = FailingSession(ACTIVE_NAME_INDEX)

    with pytest.raises(ConflictError) as caught:
        ProductService(session, EmptyRepository()).create(NEW_PRODUCT)  # type: ignore[arg-type]

    assert caught.value.code == "PRODUCT_NAME_TAKEN"
    assert session.rolled_back


def test_any_other_database_rule_is_not_reported_as_a_name_clash() -> None:
    session = FailingSession("ck_products_price_positive")

    with pytest.raises(IntegrityError):
        ProductService(session, EmptyRepository()).create(NEW_PRODUCT)  # type: ignore[arg-type]

    assert session.rolled_back
