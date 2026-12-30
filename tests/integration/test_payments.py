"""Payments: the signed callback, the fake gateway, duplicates and edge cases."""

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.signing import create_signature
from app.api.payments import is_fake_gateway_enabled
from app.db.models import AuditLog, CommissionEntry, Invoice, Order, PaymentEvent
from tests.integration.conftest import WEBHOOK_SECRET

Headers = dict[str, str]


@pytest.fixture
def online_order(client, new_customer, new_product, new_partner):
    """Place an online order as a new customer (under a partner); returns (order json, headers)."""

    def place(mode: str = "ONLINE") -> tuple[dict, Headers]:
        partner, _ = new_partner(commission_bps=1000)
        _, headers = new_customer(partner_id=partner["id"])
        product = new_product(price_paise=499_900)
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


def send_callback(client: TestClient, event: dict, secret: str = WEBHOOK_SECRET, signature: str | None = "auto"):
    body = json.dumps(event).encode()
    headers = {"Content-Type": "application/json"}
    if signature == "auto":
        headers["X-Signature"] = create_signature(body, secret)
    elif signature is not None:
        headers["X-Signature"] = signature
    return client.post("/api/payments/callback", content=body, headers=headers)


def build_event(order: dict, status: str = "SUCCEEDED", event_id: str | None = None) -> dict:
    return {
        "event_id": event_id or f"evt_{uuid.uuid4().hex}",
        "payment_reference": order["payment_reference"],
        "status": status,
    }


def count_rows(session: Session, model, *where) -> int:
    return session.scalar(select(func.count()).select_from(model).where(*where))


# --- the fake gateway (what "order pay" uses) ---


def test_successful_payment_marks_paid_and_issues_invoice(client, online_order, session) -> None:
    order, headers = online_order()

    response = client.post(
        "/api/fake-gateway/pay", json={"order_id": order["id"], "outcome": "SUCCEEDED"}, headers=headers
    )

    assert response.status_code == 200
    body = response.json()
    assert body["result"] == "PROCESSED"
    assert body["order_status"] == "PAID"
    assert body["invoice_number"].startswith("INV/")
    order_id = uuid.UUID(order["id"])
    assert count_rows(session, Invoice, Invoice.order_id == order_id) == 1
    invoice_ids = select(Invoice.id).where(Invoice.order_id == order_id)
    assert count_rows(session, CommissionEntry, CommissionEntry.invoice_id.in_(invoice_ids)) == 1


def test_failed_payment_marks_failed_without_invoice(client, online_order, session) -> None:
    order, headers = online_order()

    response = client.post(
        "/api/fake-gateway/pay", json={"order_id": order["id"], "outcome": "FAILED"}, headers=headers
    )

    assert response.json()["order_status"] == "FAILED"
    assert response.json()["invoice_number"] is None
    assert count_rows(session, Invoice, Invoice.order_id == uuid.UUID(order["id"])) == 0
    entry = session.scalars(
        select(AuditLog).where(AuditLog.entity_id == uuid.UUID(order["id"]), AuditLog.action == "ORDER_PAYMENT_FAILED")
    ).one()
    assert entry.actor_user_id is None


def test_fake_gateway_checks_the_order(client, online_order, new_customer) -> None:
    order, headers = online_order()
    offline, offline_headers = online_order(mode="OFFLINE")
    _, stranger_headers = new_customer()

    def pay(order_id: str, customer_headers: Headers):
        return client.post(
            "/api/fake-gateway/pay", json={"order_id": order_id, "outcome": "SUCCEEDED"}, headers=customer_headers
        )

    assert pay(order["id"], stranger_headers).status_code == 404  # not yours
    not_online_response = pay(offline["id"], offline_headers)
    assert (not_online_response.status_code, not_online_response.json()["error"]["code"]) == (422, "NOT_AN_ONLINE_ORDER")
    pay(order["id"], headers)
    second_response = pay(order["id"], headers)
    assert (second_response.status_code, second_response.json()["error"]["code"]) == (409, "NOT_WAITING_FOR_PAYMENT")


def test_only_customers_use_the_fake_gateway(client, online_order, admin) -> None:
    order, _ = online_order()

    response = client.post(
        "/api/fake-gateway/pay", json={"order_id": order["id"], "outcome": "SUCCEEDED"}, headers=admin
    )

    assert response.status_code == 403


def test_fake_gateway_can_be_switched_off(client, online_order) -> None:
    order, headers = online_order()
    client.app.dependency_overrides[is_fake_gateway_enabled] = lambda: False

    response = client.post(
        "/api/fake-gateway/pay", json={"order_id": order["id"], "outcome": "SUCCEEDED"}, headers=headers
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "FAKE_GATEWAY_DISABLED"


# --- the real callback ---


def test_valid_callback_is_processed(client, online_order) -> None:
    order, _ = online_order()

    response = send_callback(client, build_event(order))

    assert response.status_code == 200
    assert response.json()["result"] == "PROCESSED"
    assert response.json()["order_status"] == "PAID"


@pytest.mark.parametrize(
    ("secret", "signature"),
    [("someone-elses-secret-that-is-long-enough", "auto"), (WEBHOOK_SECRET, None), (WEBHOOK_SECRET, "sha256=abc")],
    ids=["wrong secret", "no signature", "made-up signature"],
)
def test_unsigned_or_forged_callbacks_change_nothing(client, online_order, session, secret, signature) -> None:
    order, _ = online_order()

    response = send_callback(client, build_event(order), secret=secret, signature=signature)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_SIGNATURE"
    assert session.get_one(Order, uuid.UUID(order["id"])).status == "PENDING_PAYMENT"
    assert count_rows(session, PaymentEvent, PaymentEvent.order_id == uuid.UUID(order["id"])) == 0


def test_same_event_twice_gives_one_invoice(client, online_order, session) -> None:
    order, _ = online_order()
    event = build_event(order)

    first_response = send_callback(client, event)
    second_response = send_callback(client, event)

    assert (first_response.json()["result"], second_response.json()["result"]) == ("PROCESSED", "DUPLICATE")
    assert second_response.status_code == 200  # the gateway should stop retrying
    order_id = uuid.UUID(order["id"])
    assert count_rows(session, Invoice, Invoice.order_id == order_id) == 1
    assert count_rows(session, PaymentEvent, PaymentEvent.order_id == order_id) == 1


def test_a_different_success_event_for_a_paid_order_is_ignored(client, online_order, session) -> None:
    order, _ = online_order()
    send_callback(client, build_event(order))

    later_response = send_callback(client, build_event(order))

    assert later_response.json()["result"] == "IGNORED"
    assert count_rows(session, Invoice, Invoice.order_id == uuid.UUID(order["id"])) == 1


def test_success_for_a_cancelled_order_is_recorded_but_changes_nothing(client, online_order, session) -> None:
    order, headers = online_order()
    client.post(f"/api/orders/{order['id']}/cancel", headers=headers)

    response = send_callback(client, build_event(order))

    assert response.json()["result"] == "IGNORED"
    assert response.json()["order_status"] == "CANCELLED"
    order_id = uuid.UUID(order["id"])
    assert count_rows(session, Invoice, Invoice.order_id == order_id) == 0
    assert count_rows(session, PaymentEvent, PaymentEvent.order_id == order_id) == 1
    ignored = session.scalars(
        select(AuditLog).where(AuditLog.entity_id == order_id, AuditLog.action == "PAYMENT_IGNORED")
    ).one()
    assert ignored.details["order_status"] == "CANCELLED"


def test_unknown_payment_reference_gives_404(client) -> None:
    response = send_callback(client, {"event_id": "evt_x", "payment_reference": "pay_nope", "status": "SUCCEEDED"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PAYMENT_NOT_FOUND"


def test_malformed_event_is_refused(client) -> None:
    response = send_callback(client, {"event_id": "evt_x", "status": "MAYBE"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_EVENT"
