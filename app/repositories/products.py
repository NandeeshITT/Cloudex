"""Product queries."""

import uuid
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Product


class ProductRepository(Protocol):
    def add_product(self, product: Product) -> None: ...

    def get_product(self, product_id: uuid.UUID) -> Product | None: ...

    def get_products_by_id(self, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, Product]: ...

    def list_products(
        self, include_archived: bool, archived_only: bool, limit: int, offset: int
    ) -> list[Product]: ...

    def is_active_name_taken(
        self, name: str, except_id: uuid.UUID | None = None
    ) -> bool: ...


class SqlProductRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_product(self, product: Product) -> None:
        self._session.add(product)

    def get_product(self, product_id: uuid.UUID) -> Product | None:
        return self._session.get(Product, product_id)

    def get_products_by_id(self, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, Product]:
        """The products found, by id. Missing ids are simply absent."""
        products = self._session.scalars(select(Product).where(Product.id.in_(product_ids)))
        return {product.id: product for product in products}

    def list_products(
        self, include_archived: bool, archived_only: bool, limit: int, offset: int
    ) -> list[Product]:
        # Names can repeat, so the id keeps the order the same on every page.
        query = select(Product).order_by(Product.name, Product.id).limit(limit).offset(offset)
        if archived_only:
            query = query.where(Product.is_archived.is_(True))
        elif not include_archived:
            query = query.where(Product.is_archived.is_(False))
        return list(self._session.scalars(query))

    def is_active_name_taken(
        self, name: str, except_id: uuid.UUID | None = None
    ) -> bool:
        query = select(Product.id).where(
            func.lower(Product.name) == name.lower(),
            Product.is_archived.is_(False),
        )
        if except_id is not None:
            query = query.where(Product.id != except_id)
        return self._session.scalar(query.limit(1)) is not None
