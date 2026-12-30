"""How the product service reacts when the database refuses a save."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.models import Product
from app.domain.errors import ConflictError
from app.schemas.products import ProductCreate
from app.services.products import ACTIVE_NAME_INDEX, ProductService


def build_integrity_error(constraint: str) -> IntegrityError:
    driver_error = SimpleNamespace(diag=SimpleNamespace(constraint_name=constraint))
    return IntegrityError("INSERT ...", {}, driver_error)  # type: ignore[arg-type]


class FailingSession:
    """Pretends the database broke the given rule on commit."""

    def __init__(self, constraint: str) -> None:
        self.error = build_integrity_error(constraint)
        self.rolled_back = False

    def commit(self) -> None:
        raise self.error

    def rollback(self) -> None:
        self.rolled_back = True


class EmptyRepository:
    def add_product(self, product: Product) -> None: ...

    def get_product(self, product_id: uuid.UUID) -> Product | None:
        return None

    def list_products(
        self, include_archived: bool, archived_only: bool, limit: int, offset: int
    ) -> list[Product]:
        return []

    def is_active_name_taken(self, name: str, except_id: uuid.UUID | None = None) -> bool:
        return False


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[tuple] = []

    def record_action(self, actor_id, action, entity_type, entity_id, details=None) -> None:
        self.entries.append((actor_id, action, entity_type, entity_id, details))


NEW_PRODUCT = ProductCreate(name="VPN", price_paise=100, payment_modes=["ONLINE"])
ADMIN_ID = uuid.uuid4()


def service(session: FailingSession) -> ProductService:
    return ProductService(session, EmptyRepository(), FakeAudit())  # type: ignore[arg-type]


def test_name_index_clash_becomes_a_clear_conflict() -> None:
    session = FailingSession(ACTIVE_NAME_INDEX)

    with pytest.raises(ConflictError) as caught:
        service(session).create_product(ADMIN_ID, NEW_PRODUCT)

    assert caught.value.code == "PRODUCT_NAME_TAKEN"
    assert session.rolled_back


def test_any_other_database_rule_is_not_reported_as_a_name_clash() -> None:
    session = FailingSession("ck_products_price_positive")

    with pytest.raises(IntegrityError):
        service(session).create_product(ADMIN_ID, NEW_PRODUCT)

    assert session.rolled_back


def test_audit_entry_is_added_before_the_commit() -> None:
    """Added first, so the single commit saves the change and its entry together."""
    audit = FakeAudit()

    class RecordingSession(FailingSession):
        def commit(self) -> None:
            self.entries_at_commit = list(audit.entries)

    session = RecordingSession("")
    ProductService(session, EmptyRepository(), audit).create_product(ADMIN_ID, NEW_PRODUCT)  # type: ignore[arg-type]

    [(actor, action, entity_type, _, details)] = session.entries_at_commit
    assert (actor, action, entity_type) == (ADMIN_ID, "PRODUCT_CREATED", "product")
    assert details["name"] == "VPN"
