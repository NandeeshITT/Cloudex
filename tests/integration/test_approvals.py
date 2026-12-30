"""Admin approval and rejection of offline orders."""

import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import AuditLog, CommissionEntry, Invoice, User

Headers = dict[str, str]


@pytest.fixture
def offline_order(client, new_customer, new_product, new_partner):
    """Place an order as a new customer of a 10% partner; returns (order json, customer headers)."""

    def place(mode: str = "OFFLINE", partner: bool = True) -> tuple[dict, Headers]:
        if partner:
            new_partner_data, _ = new_partner(commission_bps=1000)
            _, headers = new_customer(partner_id=new_partner_data["id"])
        else:
            _, headers = new_customer()
        product = new_product(price_paise=1_250_000)
        response = client.post(
            "/api/orders",
            json={
                "client_order_id": str(uuid.uuid4()),
                "payment_mode": mode,
                "items": [{"product_id": product["id"], "quantity": 1}],
            },
            headers=headers,
        )
        assert response.status_code == 201, response.text
        return response.json(), headers

    return place


def get_audit_entry(session: Session, order_id: str, action: str) -> AuditLog:
    return session.scalars(
        select(AuditLog).where(AuditLog.entity_id == uuid.UUID(order_id), AuditLog.action == action)
    ).one()


# --- approving ---


def test_approval_pays_the_order_with_invoice_and_commission(
    client, admin, admin_user: User, offline_order, session
) -> None:
    order, _ = offline_order()

    response = client.post(f"/api/orders/{order['id']}/approve", headers=admin)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "PAID"
    assert body["invoice_number"].startswith("INV/")
    invoice = session.scalars(select(Invoice).where(Invoice.order_id == uuid.UUID(order["id"]))).one()
    assert invoice.number == body["invoice_number"]
    commission = session.scalars(select(CommissionEntry).where(CommissionEntry.invoice_id == invoice.id)).one()
    assert commission.amount_paise == 125_000  # 10% of Rs 12,500
    # Unlike the gateway, a person did this: the audit log records which admin.
    assert get_audit_entry(session, order["id"], "ORDER_PAID").actor_user_id == admin_user.id


def test_direct_customer_approval_has_no_commission(client, admin, offline_order, session) -> None:
    order, _ = offline_order(partner=False)

    client.post(f"/api/orders/{order['id']}/approve", headers=admin)

    invoice = session.scalars(select(Invoice).where(Invoice.order_id == uuid.UUID(order["id"]))).one()
    assert session.scalar(
        select(func.count()).select_from(CommissionEntry).where(CommissionEntry.invoice_id == invoice.id)
    ) == 0


def test_online_orders_cannot_be_approved_or_rejected(client, admin, offline_order, session) -> None:
    order, _ = offline_order(mode="ONLINE")

    approve_response = client.post(f"/api/orders/{order['id']}/approve", headers=admin)
    reject_response = client.post(f"/api/orders/{order['id']}/reject", headers=admin)

    for response in (approve_response, reject_response):
        assert response.status_code == 422
        assert response.json()["error"] == {
            "code": "ONLINE_ORDER",
            "message": "Online orders are paid through the payment gateway, not approved.",
        }
    assert session.scalar(
        select(func.count()).select_from(Invoice).where(Invoice.order_id == uuid.UUID(order["id"]))
    ) == 0


# --- rejecting ---


def test_rejection_with_a_reason(client, admin, admin_user: User, offline_order, session) -> None:
    order, _ = offline_order()

    response = client.post(
        f"/api/orders/{order['id']}/reject",
        json={"reason": "  Bank transfer not received after 7 days  "},
        headers=admin,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "REJECTED"
    assert session.scalar(
        select(func.count()).select_from(Invoice).where(Invoice.order_id == uuid.UUID(order["id"]))
    ) == 0
    entry = get_audit_entry(session, order["id"], "ORDER_REJECTED")
    assert entry.actor_user_id == admin_user.id
    assert entry.details == {"from": "PENDING_APPROVAL", "reason": "Bank transfer not received after 7 days"}


def test_rejection_without_a_reason(client, admin, offline_order, session) -> None:
    order, _ = offline_order()

    response = client.post(f"/api/orders/{order['id']}/reject", headers=admin)

    assert response.json()["status"] == "REJECTED"
    assert get_audit_entry(session, order["id"], "ORDER_REJECTED").details["reason"] is None


def test_reason_has_a_length_limit(client, admin, offline_order) -> None:
    order, _ = offline_order()

    response = client.post(f"/api/orders/{order['id']}/reject", json={"reason": "x" * 501}, headers=admin)

    assert response.status_code == 422


# --- orders that are no longer waiting ---


@pytest.mark.parametrize(
    ("first_action", "second_action", "message"),
    [
        ("approve", "approve", "This order is already paid."),
        ("approve", "reject", "This order is already paid."),
        ("reject", "approve", "This order was already rejected."),
        ("reject", "reject", "This order was already rejected."),
    ],
)
def test_decided_orders_explain_themselves(client, admin, offline_order, first_action, second_action, message) -> None:
    order, _ = offline_order()
    client.post(f"/api/orders/{order['id']}/{first_action}", headers=admin)

    response = client.post(f"/api/orders/{order['id']}/{second_action}", headers=admin)

    assert response.status_code == 409
    assert response.json()["error"] == {"code": "INVALID_STATUS_CHANGE", "message": message}


def test_cancelled_order_cannot_be_approved(client, admin, offline_order) -> None:
    order, headers = offline_order()
    client.post(f"/api/orders/{order['id']}/cancel", headers=headers)

    response = client.post(f"/api/orders/{order['id']}/approve", headers=admin)

    assert response.status_code == 409
    assert response.json()["error"]["message"] == "The customer cancelled this order."


def test_customer_cannot_cancel_after_approval(client, admin, offline_order) -> None:
    order, headers = offline_order()
    client.post(f"/api/orders/{order['id']}/approve", headers=admin)

    response = client.post(f"/api/orders/{order['id']}/cancel", headers=headers)

    assert response.status_code == 409
    assert response.json()["error"]["message"] == "This order is paid and can no longer be cancelled."


def test_customer_cannot_cancel_after_rejection(client, admin, offline_order) -> None:
    order, headers = offline_order()
    client.post(f"/api/orders/{order['id']}/reject", headers=admin)

    response = client.post(f"/api/orders/{order['id']}/cancel", headers=headers)

    assert response.json()["error"]["message"] == "This order was rejected by Admin, so there is nothing to cancel."


# --- who may do it ---


def test_only_admins_approve_or_reject(client, offline_order, new_partner) -> None:
    order, customer_headers = offline_order()
    _, partner_headers = new_partner()

    for headers in (customer_headers, partner_headers):
        assert client.post(f"/api/orders/{order['id']}/approve", headers=headers).status_code == 403
        assert client.post(f"/api/orders/{order['id']}/reject", headers=headers).status_code == 403


def test_unknown_order_gives_404(client, admin) -> None:
    response = client.post(f"/api/orders/{uuid.uuid4()}/approve", headers=admin)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "ORDER_NOT_FOUND"
