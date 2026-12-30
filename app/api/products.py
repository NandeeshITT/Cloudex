"""Product endpoints."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.api.dependencies import AdminDep, CurrentUserDep, SessionDep
from app.domain.enums import Role
from app.repositories.audit import SqlAuditRepository
from app.repositories.products import SqlProductRepository
from app.schemas.products import ProductCreate, ProductOut, ProductUpdate
from app.services.products import ProductService

router = APIRouter(prefix="/api/products", tags=["products"])


def _build_product_service(session: SessionDep) -> ProductService:
    return ProductService(session, SqlProductRepository(session), SqlAuditRepository(session))


ServiceDep = Annotated[ProductService, Depends(_build_product_service)]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_product(
    body: ProductCreate, admin: AdminDep, service: ServiceDep
) -> ProductOut:
    return ProductOut.from_model(service.create_product(admin.id, body))


@router.patch("/{product_id}")
def update_product(
    product_id: uuid.UUID, body: ProductUpdate, admin: AdminDep, service: ServiceDep
) -> ProductOut:
    return ProductOut.from_model(service.update_product(admin.id, product_id, body))


@router.post("/{product_id}/archive")
def archive_product(
    product_id: uuid.UUID, admin: AdminDep, service: ServiceDep
) -> ProductOut:
    return ProductOut.from_model(service.archive_product(admin.id, product_id))


@router.post("/{product_id}/unarchive")
def unarchive_product(
    product_id: uuid.UUID, admin: AdminDep, service: ServiceDep
) -> ProductOut:
    return ProductOut.from_model(service.unarchive_product(admin.id, product_id))


@router.get("")
def list_products(
    user: CurrentUserDep,
    service: ServiceDep,
    include_archived: Annotated[bool, Query()] = False,
    archived_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ProductOut]:
    # Only admins may see archived products; others always get active ones.
    is_admin = user.role is Role.ADMIN
    products = service.list_products(
        include_archived=include_archived and is_admin,
        archived_only=archived_only and is_admin,
        limit=limit,
        offset=offset,
    )
    return [ProductOut.from_model(product) for product in products]
