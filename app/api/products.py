"""Product endpoints."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from app.adapters.security import CurrentUser
from app.api.dependencies import CurrentUserDep, SessionDep, require_role
from app.domain.enums import Role
from app.repositories.audit import SqlAuditRepository
from app.repositories.products import SqlProductRepository
from app.schemas.products import ProductCreate, ProductOut, ProductUpdate
from app.services.products import ProductService

router = APIRouter(prefix="/api/products", tags=["products"])

AdminDep = Annotated[CurrentUser, Depends(require_role(Role.ADMIN))]


def _service(session: SessionDep) -> ProductService:
    return ProductService(session, SqlProductRepository(session), SqlAuditRepository(session))


ServiceDep = Annotated[ProductService, Depends(_service)]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_product(
    body: ProductCreate, admin: AdminDep, service: ServiceDep
) -> ProductOut:
    return ProductOut.from_model(service.create(admin.id, body))


@router.patch("/{product_id}")
def update_product(
    product_id: uuid.UUID, body: ProductUpdate, admin: AdminDep, service: ServiceDep
) -> ProductOut:
    return ProductOut.from_model(service.update(admin.id, product_id, body))


@router.post("/{product_id}/archive")
def archive_product(
    product_id: uuid.UUID, admin: AdminDep, service: ServiceDep
) -> ProductOut:
    return ProductOut.from_model(service.archive(admin.id, product_id))


@router.post("/{product_id}/unarchive")
def unarchive_product(
    product_id: uuid.UUID, admin: AdminDep, service: ServiceDep
) -> ProductOut:
    return ProductOut.from_model(service.unarchive(admin.id, product_id))


@router.get("")
def list_products(
    user: CurrentUserDep,
    service: ServiceDep,
    include_archived: Annotated[bool, Query()] = False,
) -> list[ProductOut]:
    # Only admins may see archived products; others always get active ones.
    show_archived = include_archived and user.role is Role.ADMIN
    return [ProductOut.from_model(p) for p in service.list(show_archived)]
