"""Product catalog: create, edit, archive, unarchive, list."""

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.errors import get_broken_constraint_name
from app.db.models import Product
from app.domain.enums import AuditAction, PaymentMode
from app.domain.errors import ConflictError, NotFoundError
from app.repositories.audit import AuditRepository
from app.repositories.products import ProductRepository
from app.schemas.products import ProductCreate, ProductUpdate

ACTIVE_NAME_INDEX = "uq_products_active_name"
_ENTITY_TYPE = "product"


def _build_name_taken_error() -> ConflictError:
    return ConflictError(
        "PRODUCT_NAME_TAKEN", "An active product with this name already exists"
    )


def _build_unarchive_name_taken_error(name: str) -> ConflictError:
    return ConflictError(
        "PRODUCT_NAME_TAKEN",
        f"Cannot unarchive '{name}': an active product already has this name. "
        "Rename or archive that product first.",
    )


def _get_payment_modes(product: Product) -> list[str]:
    modes = [PaymentMode.ONLINE.value] if product.allows_online else []
    if product.allows_offline:
        modes.append(PaymentMode.OFFLINE.value)
    return modes


class ProductService:
    def __init__(
        self, session: Session, products: ProductRepository, audit: AuditRepository
    ) -> None:
        self._session = session
        self._products = products
        self._audit = audit

    def create_product(self, actor_id: uuid.UUID, data: ProductCreate) -> Product:
        if self._products.is_active_name_taken(data.name):
            raise _build_name_taken_error()
        product = Product(
            id=uuid.uuid4(),  # known now, so the audit entry can point to it
            name=data.name,
            price_paise=data.price_paise,
            allows_online=PaymentMode.ONLINE in data.payment_modes,
            allows_offline=PaymentMode.OFFLINE in data.payment_modes,
        )
        self._products.add_product(product)
        self._audit.record_action(
            actor_id,
            AuditAction.PRODUCT_CREATED,
            _ENTITY_TYPE,
            product.id,
            {"name": product.name, "price_paise": product.price_paise, "payment_modes": _get_payment_modes(product)},
        )
        self._commit()
        return product

    def update_product(self, actor_id: uuid.UUID, product_id: uuid.UUID, data: ProductUpdate) -> Product:
        product = self._get_product(product_id)
        if product.is_archived:
            raise ConflictError(
                "PRODUCT_ARCHIVED", "An archived product cannot be edited"
            )
        before = {"name": product.name, "price_paise": product.price_paise, "payment_modes": _get_payment_modes(product)}

        if data.name is not None:
            if self._products.is_active_name_taken(data.name, except_id=product.id):
                raise _build_name_taken_error()
            product.name = data.name
        if data.price_paise is not None:
            # Safe: orders copied the old price, so they don't change.
            product.price_paise = data.price_paise
        if data.payment_modes is not None:
            product.allows_online = PaymentMode.ONLINE in data.payment_modes
            product.allows_offline = PaymentMode.OFFLINE in data.payment_modes

        after = {"name": product.name, "price_paise": product.price_paise, "payment_modes": _get_payment_modes(product)}
        changes: dict[str, Any] = {
            field: {"from": before[field], "to": after[field]}
            for field in before
            if before[field] != after[field]
        }
        if not changes:
            return product  # nothing really changed, so nothing to save or record
        self._audit.record_action(actor_id, AuditAction.PRODUCT_UPDATED, _ENTITY_TYPE, product.id, changes)
        self._commit()
        return product

    def archive_product(self, actor_id: uuid.UUID, product_id: uuid.UUID) -> Product:
        """Hide the product from new orders. Archiving twice is harmless."""
        product = self._get_product(product_id)
        if not product.is_archived:
            product.is_archived = True
            self._audit.record_action(actor_id, AuditAction.PRODUCT_ARCHIVED, _ENTITY_TYPE, product.id)
            self._commit()
        return product

    def unarchive_product(self, actor_id: uuid.UUID, product_id: uuid.UUID) -> Product:
        """Put an archived product back on sale. Un-archiving twice is harmless."""
        product = self._get_product(product_id)
        if not product.is_archived:
            return product
        if self._products.is_active_name_taken(product.name):
            raise _build_unarchive_name_taken_error(product.name)
        product.is_archived = False
        self._audit.record_action(actor_id, AuditAction.PRODUCT_UNARCHIVED, _ENTITY_TYPE, product.id)
        self._commit(on_name_clash=lambda: _build_unarchive_name_taken_error(product.name))
        return product

    def list_products(
        self, include_archived: bool, archived_only: bool, limit: int, offset: int
    ) -> list[Product]:
        return self._products.list_products(include_archived, archived_only, limit, offset)

    def _get_product(self, product_id: uuid.UUID) -> Product:
        product = self._products.get_product(product_id)
        if product is None:
            raise NotFoundError("PRODUCT_NOT_FOUND", "Product does not exist")
        return product

    def _commit(
        self, on_name_clash: Callable[[], ConflictError] = _build_name_taken_error
    ) -> None:
        """Save the change and its audit entry together, or neither."""
        try:
            self._session.commit()
        except IntegrityError as error:
            self._session.rollback()
            # Two requests passed the name check at the same moment, and the
            # database's unique index stopped the second one. Any other broken
            # rule is a real bug: let it surface as an internal error.
            if get_broken_constraint_name(error) == ACTIVE_NAME_INDEX:
                raise on_name_clash() from error
            raise
