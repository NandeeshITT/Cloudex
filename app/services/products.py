"""Product catalog: create, edit, archive, list."""

import uuid
from collections.abc import Callable

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Product
from app.domain.enums import PaymentMode
from app.domain.errors import ConflictError, NotFoundError
from app.repositories.products import ProductRepository
from app.schemas.products import ProductCreate, ProductUpdate


ACTIVE_NAME_INDEX = "uq_products_active_name"


def _broken_constraint(error: IntegrityError) -> str | None:
    """Name of the database rule that failed, as PostgreSQL reports it."""
    diag = getattr(error.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def _name_taken() -> ConflictError:
    return ConflictError(
        "PRODUCT_NAME_TAKEN", "An active product with this name already exists"
    )


def _unarchive_name_taken(name: str) -> ConflictError:
    return ConflictError(
        "PRODUCT_NAME_TAKEN",
        f"Cannot unarchive '{name}': an active product already has this name. "
        "Rename or archive that product first.",
    )


class ProductService:
    def __init__(self, session: Session, products: ProductRepository) -> None:
        self._session = session
        self._products = products

    def create(self, data: ProductCreate) -> Product:
        if self._products.active_name_taken(data.name):
            raise _name_taken()
        product = Product(
            name=data.name,
            price_paise=data.price_paise,
            allows_online=PaymentMode.ONLINE in data.payment_modes,
            allows_offline=PaymentMode.OFFLINE in data.payment_modes,
        )
        self._products.add(product)
        self._commit()
        return product

    def update(self, product_id: uuid.UUID, data: ProductUpdate) -> Product:
        product = self._get(product_id)
        if product.is_archived:
            raise ConflictError(
                "PRODUCT_ARCHIVED", "An archived product cannot be edited"
            )
        if data.name is not None:
            if self._products.active_name_taken(data.name, except_id=product.id):
                raise _name_taken()
            product.name = data.name
        if data.price_paise is not None:
            # Safe: orders copied the old price, so they don't change.
            product.price_paise = data.price_paise
        if data.payment_modes is not None:
            product.allows_online = PaymentMode.ONLINE in data.payment_modes
            product.allows_offline = PaymentMode.OFFLINE in data.payment_modes
        self._commit()
        return product

    def archive(self, product_id: uuid.UUID) -> Product:
        """Hide the product from new orders. Archiving twice is harmless."""
        product = self._get(product_id)
        if not product.is_archived:
            product.is_archived = True
            self._commit()
        return product

    def unarchive(self, product_id: uuid.UUID) -> Product:
        """Put an archived product back on sale. Un-archiving twice is harmless."""
        product = self._get(product_id)
        if not product.is_archived:
            return product
        if self._products.active_name_taken(product.name):
            raise _unarchive_name_taken(product.name)
        product.is_archived = False
        self._commit(on_name_clash=lambda: _unarchive_name_taken(product.name))
        return product

    def list(self, include_archived: bool) -> list[Product]:
        return self._products.list(include_archived)

    def _get(self, product_id: uuid.UUID) -> Product:
        product = self._products.get(product_id)
        if product is None:
            raise NotFoundError("PRODUCT_NOT_FOUND", "Product does not exist")
        return product

    def _commit(
        self, on_name_clash: Callable[[], ConflictError] = _name_taken
    ) -> None:
        try:
            self._session.commit()
        except IntegrityError as error:
            self._session.rollback()
            # Two requests passed the name check at the same moment, and the
            # database's unique index stopped the second one. Any other broken
            # rule is a real bug: let it surface as an internal error.
            if _broken_constraint(error) == ACTIVE_NAME_INDEX:
                raise on_name_clash() from error
            raise
