"""Marking orders paid: invoice, gap-free number, commission, audit."""

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.clock import FixedClock
from app.db.models import AuditLog, CommissionEntry, Invoice, Order, User
from app.domain.errors import ConflictError
from app.repositories.audit import SqlAuditRepository
from app.repositories.invoices import SqlDocumentCounterRepository, SqlInvoiceRepository
from app.services.billing import BillingService

IST = ZoneInfo("Asia/Kolkata")
DEC_2026 = datetime(2026, 12, 26, 8, 0, tzinfo=UTC)


def build_billing_service(session: Session, moment: datetime = DEC_2026) -> BillingService:
    return BillingService(
        session,
        SqlInvoiceRepository(session),
        SqlDocumentCounterRepository(session),
        SqlAuditRepository(session),
        FixedClock(moment),
        IST,
    )


@pytest.fixture
def place_order(client, new_customer, new_product):
    """Place an order through the API as a new customer; returns the Order row."""

    def place(session: Session, partner_id: str | None = None, price: int = 499_900, mode: str = "ONLINE",
              quantity: int = 1) -> Order:
        _, headers = new_customer(partner_id=partner_id) if partner_id else new_customer()
        product = new_product(price_paise=price)
        response = client.post(
            "/api/orders",
            json={
                "client_order_id": str(uuid.uuid4()),
                "payment_mode": mode,
                "items": [{"product_id": product["id"], "quantity": quantity}],
            },
            headers=headers,
        )
        assert response.status_code == 201, response.text
        return session.get_one(Order, uuid.UUID(response.json()["id"]))

    return place


def pay_order(session: Session, order: Order, moment: datetime = DEC_2026) -> Invoice:
    invoice = build_billing_service(session, moment).mark_order_paid(order, actor_id=None)
    session.commit()
    return invoice


def get_sequence_number(number: str) -> int:
    """INV/2627/000042 -> 42"""
    return int(number.rsplit("/", 1)[1])


# --- the invoice ---


def test_paid_order_gets_a_complete_invoice(session, place_order, new_partner) -> None:
    partner, _ = new_partner(full_name="North Resellers")
    order = place_order(session, partner_id=partner["id"], price=499_900, quantity=2)

    invoice = pay_order(session, order)

    assert order.status == "PAID"
    assert invoice.number.startswith("INV/2627/")
    assert invoice.total_paise == 999_800
    assert invoice.billing_name == "Test Customer"
    assert invoice.billing_address == "1 Customer Street"
    assert invoice.partner_name == "North Resellers"
    assert invoice.issued_at == DEC_2026
    [line] = invoice.items
    assert (line.quantity, line.unit_price_paise, line.line_total_paise) == (2, 499_900, 999_800)


def test_invoice_keeps_billing_details_when_the_customer_changes(session, place_order) -> None:
    order = place_order(session)
    invoice = pay_order(session, order)
    user = session.scalars(select(User).where(User.email == invoice.billing_email)).one()

    user.full_name = "Renamed Customer"
    session.commit()

    session.refresh(invoice)
    assert invoice.billing_name == "Test Customer"


def test_numbers_follow_each_other_without_gaps(session, place_order) -> None:
    numbers = [get_sequence_number(pay_order(session, place_order(session)).number) for _ in range(3)]

    assert numbers == [numbers[0], numbers[0] + 1, numbers[0] + 2]


def test_a_rolled_back_invoice_does_not_use_up_a_number(session, place_order) -> None:
    """The counter increment is undone with the rest of the transaction: no gap."""
    first = get_sequence_number(pay_order(session, place_order(session)).number)
    order = place_order(session)

    savepoint = session.begin_nested()
    build_billing_service(session).mark_order_paid(order, actor_id=None)  # takes number first + 1 ...
    savepoint.rollback()  # ... and gives it back

    session.refresh(order)
    assert order.status == "PENDING_PAYMENT"
    assert get_sequence_number(pay_order(session, place_order(session)).number) == first + 1


def test_financial_year_starts_on_1_april_indian_time(session, place_order) -> None:
    """00:30 on 1 April in India is still 31 March in UTC: it belongs to the new year."""
    first_minutes_of_april_ist = datetime(2027, 3, 31, 19, 0, tzinfo=UTC)
    last_minute_of_march_ist = datetime(2027, 3, 31, 18, 29, tzinfo=UTC)

    old_year_invoice = pay_order(session, place_order(session), last_minute_of_march_ist)
    new_year_invoice = pay_order(session, place_order(session), first_minutes_of_april_ist)

    assert old_year_invoice.number.startswith("INV/2627/")
    assert new_year_invoice.number.startswith("INV/2728/")


def test_only_waiting_orders_can_be_paid(session, place_order) -> None:
    order = place_order(session)
    order.status = "CANCELLED"
    session.commit()
    before = session.scalar(select(func.count()).select_from(Invoice))

    with pytest.raises(ConflictError):
        build_billing_service(session).mark_order_paid(order, actor_id=None)
    session.rollback()

    assert session.scalar(select(func.count()).select_from(Invoice)) == before


def test_paying_is_audited(session, place_order) -> None:
    order = place_order(session)
    invoice = pay_order(session, order)

    entry = session.scalars(
        select(AuditLog).where(AuditLog.entity_id == order.id, AuditLog.action == "ORDER_PAID")
    ).one()
    assert entry.actor_user_id is None  # the gateway, not a person
    assert entry.details == {
        "from": "PENDING_PAYMENT",
        "invoice_number": invoice.number,
        "total_paise": 499_900,
        "commission_paise": None,
    }


# --- the commission ledger ---


def test_partner_sale_writes_a_commission_entry(session, place_order, new_partner) -> None:
    partner, _ = new_partner(commission_bps=725)
    order = place_order(session, partner_id=partner["id"], price=499_900)

    invoice = pay_order(session, order)

    entry = invoice.commission
    assert entry is not None
    assert str(entry.partner_id) == partner["id"]
    assert (entry.commission_bps, entry.amount_paise) == (725, 36_242)
    assert entry.created_at == DEC_2026


def test_direct_sale_has_no_commission(session, place_order) -> None:
    invoice = pay_order(session, place_order(session))

    assert invoice.commission is None


def test_rate_change_affects_only_future_invoices(
    session, client, admin, place_order, new_partner
) -> None:
    """Required test: old ledger entries keep the rate they were written with."""
    partner, _ = new_partner(commission_bps=1000)
    old_invoice = pay_order(session, place_order(session, partner_id=partner["id"], price=100_000))

    client.patch(f"/api/partners/{partner['id']}/commission", json={"commission_bps": 500}, headers=admin)
    new_invoice = pay_order(session, place_order(session, partner_id=partner["id"], price=100_000))

    session.refresh(old_invoice.commission)
    assert (old_invoice.commission.commission_bps, old_invoice.commission.amount_paise) == (1000, 10_000)
    assert (new_invoice.commission.commission_bps, new_invoice.commission.amount_paise) == (500, 5_000)
    total = session.scalar(
        select(func.sum(CommissionEntry.amount_paise)).where(CommissionEntry.partner_id == uuid.UUID(partner["id"]))
    )
    assert total == 15_000  # partner earnings are the sum of the entries


# --- reading invoices through the API ---


def test_invoices_are_scoped_like_orders(
    session, client, admin, place_order, new_partner, new_customer, new_product, login
) -> None:
    north, north_headers = new_partner()
    south, _ = new_partner()
    north_invoice = pay_order(session, place_order(session, partner_id=north["id"]))
    south_invoice = pay_order(session, place_order(session, partner_id=south["id"]))

    north_list = {invoice["id"] for invoice in client.get("/api/invoices", headers=north_headers).json()}
    admin_list = {invoice["id"] for invoice in client.get("/api/invoices", headers=admin).json()}

    assert north_list == {str(north_invoice.id)}
    assert {str(north_invoice.id), str(south_invoice.id)} <= admin_list
    assert client.get(f"/api/invoices/{south_invoice.id}", headers=north_headers).status_code == 404


def test_customer_reads_own_invoice_without_commission(session, client, place_order, new_partner, login) -> None:
    partner, _ = new_partner()
    order = place_order(session, partner_id=partner["id"])
    invoice = pay_order(session, order)
    email = invoice.billing_email

    response = client.get(f"/api/invoices/{invoice.id}", headers=login(email))

    assert response.status_code == 200
    body = response.json()
    assert body["number"] == invoice.number
    assert body["order_number"].startswith("ORD/")
    assert body["items"][0]["line_total_paise"] == 499_900
    assert "commission" not in str(body).lower()


def test_other_customers_get_404(session, client, place_order, new_customer) -> None:
    invoice = pay_order(session, place_order(session))
    _, stranger_headers = new_customer()

    response = client.get(f"/api/invoices/{invoice.id}", headers=stranger_headers)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "INVOICE_NOT_FOUND"
