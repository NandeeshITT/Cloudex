"""Partners and customers: creation, scoping and audit."""

import uuid
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuditLog, User
from app.domain.enums import Role

Headers = dict[str, str]


def create_partner(client: TestClient, admin: Headers, **changes: object) -> dict:
    body = {
        "email": f"partner-{uuid.uuid4().hex[:8]}@example.com",
        "full_name": "North Resellers",
        "password": "Password123",
        "commission_bps": 1000,
        "address": "5 Residency Road, Bengaluru",
    }
    response = client.post("/api/partners", json=body | changes, headers=admin)
    assert response.status_code == 201, response.text
    return response.json()


def create_customer(client: TestClient, headers: Headers, **changes: object) -> dict:
    body = {
        "email": f"customer-{uuid.uuid4().hex[:8]}@example.com",
        "full_name": "Ravi Kumar",
        "password": "Password123",
        "billing_address": "12 MG Road, Bengaluru",
    }
    response = client.post("/api/customers", json=body | changes, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def partner_login(client: TestClient, admin: Headers) -> Callable[[], tuple[dict, Headers]]:
    """Create a partner through the API, log in as them, return (partner, headers)."""

    def make() -> tuple[dict, Headers]:
        email = f"partner-{uuid.uuid4().hex[:8]}@example.com"
        partner = create_partner(client, admin, email=email)
        login_response = client.post("/api/auth/login", json={"email": email, "password": "Password123"})
        return partner, {"Authorization": f"Bearer {login_response.json()['token']}"}

    return make


# --- partners ---


def test_admin_creates_partner_who_can_then_log_in(client: TestClient, admin: Headers) -> None:
    partner = create_partner(
        client, admin, email="North@Example.com", commission_bps=725, address="  4 Beach Road  "
    )

    assert partner["email"] == "north@example.com"
    assert partner["commission_bps"] == 725
    assert partner["address"] == "4 Beach Road"
    assert partner["customer_count"] == 0
    login_response = client.post(
        "/api/auth/login", json={"email": "north@example.com", "password": "Password123"}
    )
    assert login_response.json()["role"] == "PARTNER"


def test_partner_list_counts_customers(client: TestClient, admin: Headers) -> None:
    partner = create_partner(client, admin)
    create_customer(client, admin, partner_id=partner["id"])
    create_customer(client, admin, partner_id=partner["id"])

    listed = client.get("/api/partners", headers=admin).json()

    [listed_partner] = [partner_entry for partner_entry in listed if partner_entry["id"] == partner["id"]]
    assert listed_partner["customer_count"] == 2


def test_commission_change_is_saved_and_audited(
    client: TestClient, admin: Headers, admin_user: User, session: Session
) -> None:
    partner = create_partner(client, admin, commission_bps=1000)

    response = client.patch(
        f"/api/partners/{partner['id']}/commission", json={"commission_bps": 800}, headers=admin
    )
    same_again_response = client.patch(
        f"/api/partners/{partner['id']}/commission", json={"commission_bps": 800}, headers=admin
    )

    assert response.json()["commission_bps"] == same_again_response.json()["commission_bps"] == 800
    changes = session.scalars(
        select(AuditLog).where(AuditLog.action == "PARTNER_COMMISSION_CHANGED")
    ).all()
    assert len(changes) == 1  # setting the same rate again changes nothing
    assert changes[0].actor_user_id == admin_user.id
    assert changes[0].details == {"from_bps": 1000, "to_bps": 800}


@pytest.mark.parametrize("role", [Role.PARTNER, Role.CUSTOMER])
def test_only_admin_manages_partners(
    client: TestClient, admin: Headers, as_role, role: Role
) -> None:
    partner = create_partner(client, admin)
    headers = as_role(role)

    responses = [
        client.get("/api/partners", headers=headers),
        client.post("/api/partners", json={}, headers=headers),
        client.patch(
            f"/api/partners/{partner['id']}/commission", json={"commission_bps": 0}, headers=headers
        ),
    ]

    assert [response.status_code for response in responses] == [403, 403, 403]


def test_unknown_partner_gives_404(client: TestClient, admin: Headers) -> None:
    response = client.patch(
        f"/api/partners/{uuid.uuid4()}/commission", json={"commission_bps": 0}, headers=admin
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PARTNER_NOT_FOUND"


# --- customers ---


def test_admin_creates_direct_and_partner_customers(client: TestClient, admin: Headers) -> None:
    partner = create_partner(client, admin, full_name="South Resellers")

    direct_customer = create_customer(client, admin)
    partner_customer = create_customer(client, admin, partner_id=partner["id"])

    assert direct_customer["partner_id"] is None and direct_customer["partner_name"] is None
    assert partner_customer["partner_id"] == partner["id"]
    assert partner_customer["partner_name"] == "South Resellers"


def test_partner_customers_always_belong_to_that_partner(partner_login, client: TestClient) -> None:
    partner, headers = partner_login()

    customer = create_customer(client, headers)

    assert customer["partner_id"] == partner["id"]


def test_partner_cannot_choose_another_partner(partner_login, client: TestClient) -> None:
    other_partner, _ = partner_login()
    _, headers = partner_login()

    response = client.post(
        "/api/customers",
        json={
            "email": "sneaky@example.com",
            "full_name": "Sneaky",
            "password": "Password123",
            "billing_address": "Somewhere",
            "partner_id": other_partner["id"],
        },
        headers=headers,
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "PARTNER_ID_NOT_ALLOWED"


def test_partner_sees_only_their_own_customers(
    partner_login, client: TestClient, admin: Headers
) -> None:
    _, partner_a_headers = partner_login()
    _, partner_b_headers = partner_login()
    customer_of_a = create_customer(client, partner_a_headers)
    customer_of_b = create_customer(client, partner_b_headers)
    direct_customer = create_customer(client, admin)

    seen_by_a = {customer["id"] for customer in client.get("/api/customers", headers=partner_a_headers).json()}
    seen_by_admin = {customer["id"] for customer in client.get("/api/customers", headers=admin).json()}

    assert seen_by_a == {customer_of_a["id"]}
    assert {customer_of_a["id"], customer_of_b["id"], direct_customer["id"]} <= seen_by_admin


def test_customers_cannot_use_customer_endpoints(client: TestClient, as_role) -> None:
    headers = as_role(Role.CUSTOMER)

    assert client.get("/api/customers", headers=headers).status_code == 403
    assert client.post("/api/customers", json={}, headers=headers).status_code == 403


def test_admin_with_unknown_partner_gets_404(client: TestClient, admin: Headers) -> None:
    response = client.post(
        "/api/customers",
        json={
            "email": "x@example.com",
            "full_name": "X",
            "password": "Password123",
            "billing_address": "Somewhere",
            "partner_id": str(uuid.uuid4()),
        },
        headers=admin,
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PARTNER_NOT_FOUND"


def test_customer_creation_is_audited_with_the_creator(
    partner_login, client: TestClient, session: Session
) -> None:
    partner, headers = partner_login()

    customer = create_customer(client, headers, email="meera@example.com")

    [entry] = session.scalars(
        select(AuditLog).where(AuditLog.entity_id == uuid.UUID(customer["id"]))
    ).all()
    partner_user_id = session.scalar(select(User.id).where(User.email == partner["email"]))
    assert entry.action == "CUSTOMER_CREATED"
    assert entry.actor_user_id == partner_user_id
    assert entry.details["email"] == "meera@example.com"
    assert entry.details["partner_id"] == partner["id"]
    assert "password" not in str(entry.details).lower()


# --- shared rules ---


def test_email_must_be_unique_across_all_accounts(client: TestClient, admin: Headers) -> None:
    create_partner(client, admin, email="taken@example.com")

    customer_response = client.post(
        "/api/customers",
        json={
            "email": "TAKEN@example.com",
            "full_name": "Someone",
            "password": "Password123",
            "billing_address": "Somewhere",
        },
        headers=admin,
    )

    assert customer_response.status_code == 409
    assert customer_response.json()["error"]["code"] == "EMAIL_TAKEN"


def test_failed_creation_saves_nothing(client: TestClient, admin: Headers, session: Session) -> None:
    create_partner(client, admin, email="taken@example.com")

    client.post(
        "/api/partners",
        json={
            "email": "taken@example.com",
            "full_name": "Copy",
            "password": "Password123",
            "commission_bps": 500,
            "address": "Somewhere",
        },
        headers=admin,
    )

    assert session.scalars(select(User).where(User.full_name == "Copy")).all() == []
    created = session.scalars(select(AuditLog).where(AuditLog.action == "PARTNER_CREATED")).all()
    assert len(created) == 1


# --- paging ---


def test_partner_pages_cover_same_named_partners_once(client: TestClient, admin: Headers) -> None:
    created = {create_partner(client, admin, full_name="Same Name")["id"] for _ in range(3)}

    pages = [
        client.get(f"/api/partners?limit=1&offset={offset}", headers=admin).json()
        for offset in range(3)
    ]

    assert [len(page) for page in pages] == [1, 1, 1]
    assert {page[0]["id"] for page in pages} == created


def test_customer_pages_stay_inside_the_partners_own_customers(
    partner_login, client: TestClient, admin: Headers
) -> None:
    _, headers = partner_login()
    # All have the same name, so only the id decides their order.
    own_customer_ids = {create_customer(client, headers)["id"] for _ in range(3)}
    create_customer(client, admin)

    first_page = client.get("/api/customers?limit=2", headers=headers).json()
    second_page = client.get("/api/customers?limit=2&offset=2", headers=headers).json()

    assert (len(first_page), len(second_page)) == (2, 1)
    assert {customer["id"] for customer in first_page + second_page} == own_customer_ids
