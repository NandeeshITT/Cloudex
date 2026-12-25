import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.security import CurrentUser, TokenService
from app.db.models import Product
from app.domain.enums import Role


@pytest.fixture
def as_role(tokens: TokenService):
    def headers(role: Role) -> dict[str, str]:
        token = tokens.create(CurrentUser(id=uuid.uuid4(), role=role))
        return {"Authorization": f"Bearer {token}"}

    return headers


@pytest.fixture
def admin(as_role) -> dict[str, str]:
    return as_role(Role.ADMIN)


def create(client: TestClient, admin: dict[str, str], **changes: object) -> dict:
    body = {"name": "Cloud Backup", "price_paise": 499_900, "payment_modes": ["ONLINE"]}
    response = client.post("/api/products", json=body | changes, headers=admin)
    assert response.status_code == 201, response.text
    return response.json()


def test_admin_creates_product(client: TestClient, admin: dict[str, str]) -> None:
    product = create(client, admin, payment_modes=["OFFLINE", "ONLINE"])

    assert product["name"] == "Cloud Backup"
    assert product["price_paise"] == 499_900
    assert product["payment_modes"] == ["ONLINE", "OFFLINE"]
    assert product["is_archived"] is False


@pytest.mark.parametrize("role", [Role.PARTNER, Role.CUSTOMER])
def test_only_admin_can_change_products(
    client: TestClient, admin: dict[str, str], as_role, role: Role
) -> None:
    product_id = create(client, admin)["id"]
    headers = as_role(role)
    body = {"name": "X", "price_paise": 100, "payment_modes": ["ONLINE"]}

    responses = [
        client.post("/api/products", json=body, headers=headers),
        client.patch(f"/api/products/{product_id}", json={"price_paise": 100}, headers=headers),
        client.post(f"/api/products/{product_id}/archive", headers=headers),
    ]

    assert [r.status_code for r in responses] == [403, 403, 403]


def test_listing_needs_login(client: TestClient) -> None:
    assert client.get("/api/products").status_code == 401


def test_edit_changes_only_sent_fields(client: TestClient, admin: dict[str, str]) -> None:
    product = create(client, admin)

    response = client.patch(
        f"/api/products/{product['id']}", json={"price_paise": 599_900}, headers=admin
    )

    assert response.status_code == 200
    assert response.json()["price_paise"] == 599_900
    assert response.json()["name"] == product["name"]
    assert response.json()["payment_modes"] == ["ONLINE"]


def test_archived_products_are_hidden_from_customers(
    client: TestClient, admin: dict[str, str], as_role
) -> None:
    kept = create(client, admin, name="Kept")
    archived = create(client, admin, name="Archived")
    client.post(f"/api/products/{archived['id']}/archive", headers=admin)

    customer_view = client.get(
        "/api/products?include_archived=true", headers=as_role(Role.CUSTOMER)
    )
    admin_view = client.get("/api/products?include_archived=true", headers=admin)

    assert [p["id"] for p in customer_view.json()] == [kept["id"]]
    assert {p["id"] for p in admin_view.json()} == {kept["id"], archived["id"]}


def test_archive_twice_is_harmless_and_keeps_the_row(
    client: TestClient, admin: dict[str, str], session: Session
) -> None:
    product_id = create(client, admin)["id"]

    first = client.post(f"/api/products/{product_id}/archive", headers=admin)
    second = client.post(f"/api/products/{product_id}/archive", headers=admin)

    assert first.status_code == second.status_code == 200
    assert second.json()["is_archived"] is True
    stored = session.scalar(select(Product).where(Product.id == uuid.UUID(product_id)))
    assert stored is not None


def test_archived_product_cannot_be_edited(client: TestClient, admin: dict[str, str]) -> None:
    product_id = create(client, admin)["id"]
    client.post(f"/api/products/{product_id}/archive", headers=admin)

    response = client.patch(
        f"/api/products/{product_id}", json={"price_paise": 100}, headers=admin
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "PRODUCT_ARCHIVED"


def test_active_names_are_unique_ignoring_case(
    client: TestClient, admin: dict[str, str]
) -> None:
    first = create(client, admin, name="Cloud Backup")
    other = create(client, admin, name="Email Hosting")

    duplicate = client.post(
        "/api/products",
        json={"name": "cloud backup", "price_paise": 100, "payment_modes": ["ONLINE"]},
        headers=admin,
    )
    rename = client.patch(
        f"/api/products/{other['id']}", json={"name": "CLOUD BACKUP"}, headers=admin
    )

    assert duplicate.status_code == rename.status_code == 409
    assert duplicate.json()["error"]["code"] == "PRODUCT_NAME_TAKEN"

    client.post(f"/api/products/{first['id']}/archive", headers=admin)
    assert create(client, admin, name="Cloud Backup")["is_archived"] is False


def test_database_also_blocks_duplicate_active_names(session: Session) -> None:
    """The last line of defence, if two requests pass the check at the same moment."""
    from sqlalchemy.exc import IntegrityError

    from app.services.products import ACTIVE_NAME_INDEX

    for _ in range(2):
        session.add(
            Product(name="Same", price_paise=100, allows_online=True, allows_offline=False)
        )
    with pytest.raises(IntegrityError) as caught:
        session.flush()

    # The service relies on PostgreSQL naming the broken rule exactly like this.
    assert caught.value.orig.diag.constraint_name == ACTIVE_NAME_INDEX


def test_unarchive_puts_product_back_on_sale(
    client: TestClient, admin: dict[str, str], as_role
) -> None:
    product_id = create(client, admin)["id"]
    client.post(f"/api/products/{product_id}/archive", headers=admin)

    response = client.post(f"/api/products/{product_id}/unarchive", headers=admin)
    again = client.post(f"/api/products/{product_id}/unarchive", headers=admin)
    customer_view = client.get("/api/products", headers=as_role(Role.CUSTOMER))

    assert response.status_code == again.status_code == 200
    assert response.json()["is_archived"] is False
    assert product_id in [p["id"] for p in customer_view.json()]


def test_unarchive_refuses_when_an_active_product_has_the_name(
    client: TestClient, admin: dict[str, str]
) -> None:
    old = create(client, admin, name="Cloud Backup")
    client.post(f"/api/products/{old['id']}/archive", headers=admin)
    create(client, admin, name="CLOUD BACKUP")

    response = client.post(f"/api/products/{old['id']}/unarchive", headers=admin)

    assert response.status_code == 409
    assert response.json()["error"] == {
        "code": "PRODUCT_NAME_TAKEN",
        "message": "Cannot unarchive 'Cloud Backup': an active product already has "
        "this name. Rename or archive that product first.",
    }


@pytest.mark.parametrize("role", [Role.PARTNER, Role.CUSTOMER])
def test_only_admin_can_unarchive(
    client: TestClient, admin: dict[str, str], as_role, role: Role
) -> None:
    product_id = create(client, admin)["id"]
    client.post(f"/api/products/{product_id}/archive", headers=admin)

    response = client.post(f"/api/products/{product_id}/unarchive", headers=as_role(role))

    assert response.status_code == 403


def test_unknown_product_gives_404(client: TestClient, admin: dict[str, str]) -> None:
    response = client.post(f"/api/products/{uuid.uuid4()}/archive", headers=admin)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PRODUCT_NOT_FOUND"
