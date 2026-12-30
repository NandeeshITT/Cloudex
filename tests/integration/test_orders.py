"""Orders: placing, the rules, scoping, cancelling, audit."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import AuditLog, Order

Headers = dict[str, str]


def place_order(
    client: TestClient, headers: Headers, items: list[tuple[str, int]], mode: str = "ONLINE",
    client_order_id: str | None = None,
):
    return client.post(
        "/api/orders",
        json={
            "client_order_id": client_order_id or str(uuid.uuid4()),
            "payment_mode": mode,
            "items": [{"product_id": product_id, "quantity": quantity} for product_id, quantity in items],
        },
        headers=headers,
    )


@pytest.fixture
def customer(new_customer):
    return new_customer()


# --- placing ---


def test_online_order_waits_for_payment(client, customer, new_product) -> None:
    _, headers = customer
    backup = new_product(name="Cloud Backup", price_paise=499_900)
    mail = new_product(name="Email Hosting", price_paise=119_900)

    response = place_order(client, headers, [(backup["id"], 2), (mail["id"], 1)])

    assert response.status_code == 201
    order = response.json()
    assert order["status"] == "PENDING_PAYMENT"
    assert order["number"].startswith("ORD/")
    assert order["payment_reference"].startswith("pay_")
    assert order["total_paise"] == 2 * 499_900 + 119_900
    assert {(item["product_name"], item["quantity"], item["line_total_paise"]) for item in order["items"]} == {
        ("Cloud Backup", 2, 999_800),
        ("Email Hosting", 1, 119_900),
    }


def test_offline_order_waits_for_approval(client, customer, new_product) -> None:
    _, headers = customer

    order = place_order(client, headers, [(new_product()["id"], 1)], mode="OFFLINE").json()

    assert order["status"] == "PENDING_APPROVAL"
    assert order["payment_reference"] is None


def test_repeated_product_lines_are_combined(client, customer, new_product) -> None:
    _, headers = customer
    product = new_product(price_paise=100_000)

    order = place_order(client, headers, [(product["id"], 1), (product["id"], 2)]).json()

    assert [(item["quantity"], item["line_total_paise"]) for item in order["items"]] == [(3, 300_000)]


def test_quantity_limit_applies_after_combining(client, customer, new_product) -> None:
    _, headers = customer
    product = new_product(name="Cloud Backup")

    response = place_order(client, headers, [(product["id"], 60), (product["id"], 60)])

    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "QUANTITY_TOO_HIGH",
        "message": "Quantity for Cloud Backup is 120; the maximum is 100",
    }


def test_editing_a_product_never_changes_an_existing_order(
    client, customer, new_product, admin
) -> None:
    """Required test: the order keeps the name and price it was placed with."""
    _, headers = customer
    product = new_product(name="Cloud Backup", price_paise=499_900)
    order = place_order(client, headers, [(product["id"], 1)]).json()

    client.patch(
        f"/api/products/{product['id']}",
        json={"name": "Cloud Backup Pro", "price_paise": 999_900},
        headers=admin,
    )

    order_after_edit = client.get(f"/api/orders/{order['id']}", headers=headers).json()
    assert order_after_edit["total_paise"] == 499_900
    assert order_after_edit["items"][0]["product_name"] == "Cloud Backup"
    assert order_after_edit["items"][0]["unit_price_paise"] == 499_900


def test_archived_product_cannot_be_ordered(client, customer, new_product, admin) -> None:
    _, headers = customer
    product = new_product(name="Old Plan")
    client.post(f"/api/products/{product['id']}/archive", headers=admin)

    response = place_order(client, headers, [(product["id"], 1)])

    assert response.status_code == 422
    assert response.json()["error"] == {"code": "PRODUCT_ARCHIVED", "message": "Old Plan is no longer sold"}


def test_unknown_product_gives_404(client, customer) -> None:
    _, headers = customer

    response = place_order(client, headers, [(str(uuid.uuid4()), 1)])

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PRODUCT_NOT_FOUND"


def test_payment_mode_must_suit_every_product(client, customer, new_product) -> None:
    _, headers = customer
    both = new_product(payment_modes=["ONLINE", "OFFLINE"])
    offline_only = new_product(name="Dedicated Server", payment_modes=["OFFLINE"])

    response = place_order(client, headers, [(both["id"], 1), (offline_only["id"], 1)], mode="ONLINE")

    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "PAYMENT_MODE_NOT_ALLOWED",
        "message": "Online payment is not available for: Dedicated Server",
    }


def test_products_with_no_common_mode_must_be_split(client, customer, new_product) -> None:
    _, headers = customer
    online_only = new_product(payment_modes=["ONLINE"])
    offline_only = new_product(payment_modes=["OFFLINE"])

    response = place_order(client, headers, [(online_only["id"], 1), (offline_only["id"], 1)])

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "NO_COMMON_PAYMENT_MODE"


def test_retry_returns_the_original_order(client, customer, new_product, session: Session) -> None:
    _, headers = customer
    product = new_product()
    client_order_id = str(uuid.uuid4())

    first_response = place_order(client, headers, [(product["id"], 1)], client_order_id=client_order_id)
    retry_response = place_order(client, headers, [(product["id"], 5)], client_order_id=client_order_id)

    assert (first_response.status_code, retry_response.status_code) == (201, 200)
    assert retry_response.json()["id"] == first_response.json()["id"]
    assert retry_response.json()["items"][0]["quantity"] == 1  # the original, not the retry's contents
    count = session.scalar(
        select(func.count()).select_from(Order).where(Order.client_order_id == uuid.UUID(client_order_id))
    )
    assert count == 1


def test_order_copies_the_customers_partner(client, new_partner, new_customer, new_product) -> None:
    partner, _ = new_partner(full_name="North Resellers")
    _, headers = new_customer(partner_id=partner["id"])

    order = place_order(client, headers, [(new_product()["id"], 1)]).json()

    assert order["partner_name"] == "North Resellers"


@pytest.mark.parametrize("role_fixture", ["admin", "partner_headers"])
def test_only_customers_place_orders(client, new_product, request, new_partner, role_fixture) -> None:
    headers = request.getfixturevalue("admin") if role_fixture == "admin" else new_partner()[1]

    response = place_order(client, headers, [(new_product()["id"], 1)])

    assert response.status_code == 403


def test_placing_an_order_needs_login(client, new_product, session: Session) -> None:
    product = new_product()
    before = session.scalar(select(func.count()).select_from(Order))

    response = place_order(client, {}, [(product["id"], 1)])  # a valid order, but no token

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "NOT_AUTHENTICATED"
    assert session.scalar(select(func.count()).select_from(Order)) == before


# --- scoping: who sees which orders ---


def test_customers_see_only_their_own_orders(client, new_customer, new_product) -> None:
    _, alice_headers = new_customer()
    _, bob_headers = new_customer()
    product = new_product()
    alice_order = place_order(client, alice_headers, [(product["id"], 1)]).json()
    place_order(client, bob_headers, [(product["id"], 1)])

    listed = {order["id"] for order in client.get("/api/orders", headers=alice_headers).json()}
    bob_reads_alice_response = client.get(f"/api/orders/{alice_order['id']}", headers=bob_headers)

    assert listed == {alice_order["id"]}
    assert bob_reads_alice_response.status_code == 404  # 404, not 403: existence isn't revealed


def test_partners_see_only_their_customers_orders(
    client, new_partner, new_customer, new_product, admin
) -> None:
    north, north_headers = new_partner()
    south, _ = new_partner()
    _, north_customer_headers = new_customer(partner_id=north["id"])
    _, south_customer_headers = new_customer(partner_id=south["id"])
    _, direct_customer_headers = new_customer()
    product = new_product()
    north_order = place_order(client, north_customer_headers, [(product["id"], 1)]).json()
    south_order = place_order(client, south_customer_headers, [(product["id"], 1)]).json()
    direct_order = place_order(client, direct_customer_headers, [(product["id"], 1)]).json()

    listed = {order["id"] for order in client.get("/api/orders", headers=north_headers).json()}
    admin_listed = {order["id"] for order in client.get("/api/orders", headers=admin).json()}

    assert listed == {north_order["id"]}
    assert client.get(f"/api/orders/{south_order['id']}", headers=north_headers).status_code == 404
    assert client.get(f"/api/orders/{direct_order['id']}", headers=north_headers).status_code == 404
    assert {north_order["id"], south_order["id"], direct_order["id"]} <= admin_listed


def test_status_filter_and_paging(client, customer, new_product, admin) -> None:
    _, headers = customer
    product = new_product()
    offline = place_order(client, headers, [(product["id"], 1)], mode="OFFLINE").json()
    place_order(client, headers, [(product["id"], 1)], mode="ONLINE")
    newest = place_order(client, headers, [(product["id"], 1)], mode="ONLINE").json()

    pending_approval = client.get("/api/orders?status=PENDING_APPROVAL", headers=headers).json()
    first_page = client.get("/api/orders?limit=1", headers=headers).json()

    assert [order["id"] for order in pending_approval] == [offline["id"]]
    assert [order["id"] for order in first_page] == [newest["id"]]  # newest first


# --- cancelling ---


def test_customer_cancels_an_unpaid_order(client, customer, new_product, session: Session) -> None:
    _, headers = customer
    order = place_order(client, headers, [(new_product()["id"], 1)], mode="OFFLINE").json()

    response = client.post(f"/api/orders/{order['id']}/cancel", headers=headers)
    second_response = client.post(f"/api/orders/{order['id']}/cancel", headers=headers)

    assert response.status_code == 200
    assert response.json()["status"] == "CANCELLED"
    assert second_response.status_code == 409
    assert second_response.json()["error"] == {
        "code": "INVALID_STATUS_CHANGE",
        "message": "This order is already cancelled.",
    }


@pytest.mark.parametrize(
    ("status", "message"),
    [
        ("PAID", "This order is paid and can no longer be cancelled."),
        ("FAILED", "This order's payment failed, so there is nothing to cancel."),
        ("REJECTED", "This order was rejected by Admin, so there is nothing to cancel."),
    ],
)
def test_finished_orders_explain_why_they_cannot_be_cancelled(
    client, customer, new_product, session: Session, status: str, message: str
) -> None:
    _, headers = customer
    mode = "OFFLINE" if status == "REJECTED" else "ONLINE"
    order = place_order(client, headers, [(new_product()["id"], 1)], mode=mode).json()
    # Payments and approvals don't exist yet, so put the order in that state directly.
    session.get(Order, uuid.UUID(order["id"])).status = status
    session.commit()

    response = client.post(f"/api/orders/{order['id']}/cancel", headers=headers)

    assert response.status_code == 409
    assert response.json()["error"] == {"code": "INVALID_STATUS_CHANGE", "message": message}


def test_nobody_cancels_someone_elses_order(client, new_customer, new_product, admin, new_partner) -> None:
    _, alice_headers = new_customer()
    _, bob_headers = new_customer()
    order = place_order(client, alice_headers, [(new_product()["id"], 1)]).json()

    assert client.post(f"/api/orders/{order['id']}/cancel", headers=bob_headers).status_code == 404
    assert client.post(f"/api/orders/{order['id']}/cancel", headers=admin).status_code == 403
    assert client.post(f"/api/orders/{order['id']}/cancel", headers=new_partner()[1]).status_code == 403


# --- audit ---


def test_placing_and_cancelling_are_audited(client, customer, new_product, session: Session) -> None:
    _, headers = customer
    order = place_order(client, headers, [(new_product(price_paise=100_000)["id"], 2)], mode="OFFLINE").json()
    client.post(f"/api/orders/{order['id']}/cancel", headers=headers)

    entries = session.scalars(
        select(AuditLog).where(AuditLog.entity_id == uuid.UUID(order["id"])).order_by(AuditLog.created_at)
    ).all()

    assert [entry.action for entry in entries] == ["ORDER_PLACED", "ORDER_CANCELLED"]
    assert entries[0].details == {"status": "PENDING_APPROVAL", "payment_mode": "OFFLINE", "total_paise": 200_000}
    assert entries[1].details == {"from": "PENDING_APPROVAL"}


def test_failed_order_saves_nothing(client, customer, new_product, session: Session) -> None:
    _, headers = customer
    before = session.scalar(select(func.count()).select_from(Order))

    place_order(client, headers, [(new_product(payment_modes=["OFFLINE"])["id"], 1)], mode="ONLINE")

    assert session.scalar(select(func.count()).select_from(Order)) == before
