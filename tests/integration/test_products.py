import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuditLog, Product, User
from app.domain.enums import Role


def get_audit_entries(session: Session, product_id: str) -> list[AuditLog]:
    query = (
        select(AuditLog)
        .where(AuditLog.entity_id == uuid.UUID(product_id))
        .order_by(AuditLog.created_at)
    )
    return list(session.scalars(query))


def create_product(client: TestClient, admin: dict[str, str], **changes: object) -> dict:
    body = {"name": "Cloud Backup", "price_paise": 499_900, "payment_modes": ["ONLINE"]}
    response = client.post("/api/products", json=body | changes, headers=admin)
    assert response.status_code == 201, response.text
    return response.json()


def test_admin_creates_product(client: TestClient, admin: dict[str, str]) -> None:
    product = create_product(client, admin, payment_modes=["OFFLINE", "ONLINE"])

    assert product["name"] == "Cloud Backup"
    assert product["price_paise"] == 499_900
    assert product["payment_modes"] == ["ONLINE", "OFFLINE"]
    assert product["is_archived"] is False


@pytest.mark.parametrize("role", [Role.PARTNER, Role.CUSTOMER])
def test_only_admin_can_change_products(
    client: TestClient, admin: dict[str, str], as_role, role: Role
) -> None:
    product_id = create_product(client, admin)["id"]
    headers = as_role(role)
    body = {"name": "X", "price_paise": 100, "payment_modes": ["ONLINE"]}

    responses = [
        client.post("/api/products", json=body, headers=headers),
        client.patch(f"/api/products/{product_id}", json={"price_paise": 100}, headers=headers),
        client.post(f"/api/products/{product_id}/archive", headers=headers),
    ]

    assert [response.status_code for response in responses] == [403, 403, 403]


def test_listing_needs_login(client: TestClient) -> None:
    assert client.get("/api/products").status_code == 401


def test_edit_changes_only_sent_fields(client: TestClient, admin: dict[str, str]) -> None:
    product = create_product(client, admin)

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
    kept = create_product(client, admin, name="Kept")
    archived = create_product(client, admin, name="Archived")
    client.post(f"/api/products/{archived['id']}/archive", headers=admin)

    customer_view = client.get(
        "/api/products?include_archived=true", headers=as_role(Role.CUSTOMER)
    )
    admin_view = client.get("/api/products?include_archived=true", headers=admin)

    assert [product["id"] for product in customer_view.json()] == [kept["id"]]
    assert {product["id"] for product in admin_view.json()} == {kept["id"], archived["id"]}


def test_archive_twice_is_harmless_and_keeps_the_row(
    client: TestClient, admin: dict[str, str], session: Session
) -> None:
    product_id = create_product(client, admin)["id"]

    first_response = client.post(f"/api/products/{product_id}/archive", headers=admin)
    second_response = client.post(f"/api/products/{product_id}/archive", headers=admin)

    assert first_response.status_code == second_response.status_code == 200
    assert second_response.json()["is_archived"] is True
    stored_product = session.scalar(select(Product).where(Product.id == uuid.UUID(product_id)))
    assert stored_product is not None


def test_archived_product_cannot_be_edited(client: TestClient, admin: dict[str, str]) -> None:
    product_id = create_product(client, admin)["id"]
    client.post(f"/api/products/{product_id}/archive", headers=admin)

    response = client.patch(
        f"/api/products/{product_id}", json={"price_paise": 100}, headers=admin
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "PRODUCT_ARCHIVED"


def test_active_names_are_unique_ignoring_case(
    client: TestClient, admin: dict[str, str]
) -> None:
    first = create_product(client, admin, name="Cloud Backup")
    other = create_product(client, admin, name="Email Hosting")

    duplicate_response = client.post(
        "/api/products",
        json={"name": "cloud backup", "price_paise": 100, "payment_modes": ["ONLINE"]},
        headers=admin,
    )
    rename_response = client.patch(
        f"/api/products/{other['id']}", json={"name": "CLOUD BACKUP"}, headers=admin
    )

    assert duplicate_response.status_code == rename_response.status_code == 409
    assert duplicate_response.json()["error"]["code"] == "PRODUCT_NAME_TAKEN"

    client.post(f"/api/products/{first['id']}/archive", headers=admin)
    assert create_product(client, admin, name="Cloud Backup")["is_archived"] is False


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
    product_id = create_product(client, admin)["id"]
    client.post(f"/api/products/{product_id}/archive", headers=admin)

    response = client.post(f"/api/products/{product_id}/unarchive", headers=admin)
    second_response = client.post(f"/api/products/{product_id}/unarchive", headers=admin)
    customer_view = client.get("/api/products", headers=as_role(Role.CUSTOMER))

    assert response.status_code == second_response.status_code == 200
    assert response.json()["is_archived"] is False
    assert product_id in [product["id"] for product in customer_view.json()]


def test_unarchive_refuses_when_an_active_product_has_the_name(
    client: TestClient, admin: dict[str, str]
) -> None:
    archived_product = create_product(client, admin, name="Cloud Backup")
    client.post(f"/api/products/{archived_product['id']}/archive", headers=admin)
    create_product(client, admin, name="CLOUD BACKUP")

    response = client.post(f"/api/products/{archived_product['id']}/unarchive", headers=admin)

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
    product_id = create_product(client, admin)["id"]
    client.post(f"/api/products/{product_id}/archive", headers=admin)

    response = client.post(f"/api/products/{product_id}/unarchive", headers=as_role(role))

    assert response.status_code == 403


# --- Audit log ---


def test_create_records_who_did_it_and_what(
    client: TestClient, admin: dict[str, str], admin_user: User, session: Session
) -> None:
    product = create_product(client, admin, payment_modes=["ONLINE", "OFFLINE"])

    [entry] = get_audit_entries(session, product["id"])
    assert entry.action == "PRODUCT_CREATED"
    assert entry.actor_user_id == admin_user.id
    assert entry.entity_type == "product"
    assert entry.details == {
        "name": "Cloud Backup",
        "price_paise": 499_900,
        "payment_modes": ["ONLINE", "OFFLINE"],
    }


def test_edit_records_only_what_changed(
    client: TestClient, admin: dict[str, str], session: Session
) -> None:
    product_id = create_product(client, admin)["id"]

    client.patch(
        f"/api/products/{product_id}",
        json={"name": "Cloud Backup", "price_paise": 599_900},
        headers=admin,
    )

    entry = get_audit_entries(session, product_id)[-1]
    assert entry.action == "PRODUCT_UPDATED"
    assert entry.details == {"price_paise": {"from": 499_900, "to": 599_900}}


def test_actions_that_change_nothing_are_not_recorded(
    client: TestClient, admin: dict[str, str], session: Session
) -> None:
    product_id = create_product(client, admin)["id"]

    client.patch(f"/api/products/{product_id}", json={"price_paise": 499_900}, headers=admin)
    client.post(f"/api/products/{product_id}/unarchive", headers=admin)
    client.post(f"/api/products/{product_id}/archive", headers=admin)
    client.post(f"/api/products/{product_id}/archive", headers=admin)

    assert [entry.action for entry in get_audit_entries(session, product_id)] == [
        "PRODUCT_CREATED",
        "PRODUCT_ARCHIVED",
    ]


def test_archive_and_unarchive_are_recorded(
    client: TestClient, admin: dict[str, str], session: Session
) -> None:
    product_id = create_product(client, admin)["id"]

    client.post(f"/api/products/{product_id}/archive", headers=admin)
    client.post(f"/api/products/{product_id}/unarchive", headers=admin)

    assert [entry.action for entry in get_audit_entries(session, product_id)] == [
        "PRODUCT_CREATED",
        "PRODUCT_ARCHIVED",
        "PRODUCT_UNARCHIVED",
    ]


def test_failed_action_leaves_no_audit_entry(
    client: TestClient, admin: dict[str, str], session: Session
) -> None:
    create_product(client, admin, name="Cloud Backup")

    response = client.post(
        "/api/products",
        json={"name": "cloud backup", "price_paise": 100, "payment_modes": ["ONLINE"]},
        headers=admin,
    )

    assert response.status_code == 409
    created = session.scalars(
        select(AuditLog).where(AuditLog.action == "PRODUCT_CREATED")
    ).all()
    assert len(created) == 1


def test_unknown_product_gives_404(client: TestClient, admin: dict[str, str]) -> None:
    response = client.post(f"/api/products/{uuid.uuid4()}/archive", headers=admin)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PRODUCT_NOT_FOUND"


# --- paging ---


def test_product_pages_cover_everything_once(client: TestClient, admin: dict[str, str]) -> None:
    created = [create_product(client, admin, name=name)["id"] for name in ("Alpha", "Beta", "Gamma")]

    pages = [
        client.get(f"/api/products?limit=2&offset={offset}", headers=admin).json()
        for offset in (0, 2, 4)
    ]

    assert [[product["id"] for product in page] for page in pages] == [created[:2], created[2:], []]


def test_archived_only_is_for_admins(client: TestClient, admin: dict[str, str], as_role) -> None:
    kept = create_product(client, admin, name="Kept")
    archived = create_product(client, admin, name="Archived")
    client.post(f"/api/products/{archived['id']}/archive", headers=admin)

    admin_view = client.get("/api/products?archived_only=true", headers=admin).json()
    customer_view = client.get(
        "/api/products?archived_only=true", headers=as_role(Role.CUSTOMER)
    ).json()

    assert [product["id"] for product in admin_view] == [archived["id"]]
    assert [product["id"] for product in customer_view] == [kept["id"]]


@pytest.mark.parametrize("path", ["/api/products", "/api/partners", "/api/customers"])
@pytest.mark.parametrize("query", ["limit=0", "limit=201", "offset=-1"])
def test_bad_paging_values_are_refused(
    client: TestClient, admin: dict[str, str], path: str, query: str
) -> None:
    assert client.get(f"{path}?{query}", headers=admin).status_code == 422
