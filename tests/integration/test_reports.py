"""Reports: monthly revenue, partner commission, customer spend."""

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import Session

from app.adapters.clock import FixedClock
from app.db.models import Order
from app.repositories.audit import SqlAuditRepository
from app.repositories.invoices import SqlDocumentCounterRepository, SqlInvoiceRepository
from app.services.billing import BillingService

IST = ZoneInfo("Asia/Kolkata")
MID_DECEMBER = datetime(2030, 12, 15, 6, 0, tzinfo=UTC)
LAST_MINUTE_OF_DECEMBER_IST = datetime(2030, 12, 31, 18, 29, tzinfo=UTC)  # 23:59 IST on 31 Dec
HALF_PAST_MIDNIGHT_1_JAN_IST = datetime(2030, 12, 31, 19, 0, tzinfo=UTC)  # 00:30 IST, still 31 Dec in UTC


@pytest.fixture
def sale(session: Session, client, new_product):
    """Place an order for `customer` and pay it at `moment`; returns the order id."""

    def make(customer_headers: dict, price: int, moment: datetime, quantity: int = 1, product: dict | None = None) -> str:
        product = product or new_product(price_paise=price)
        response = client.post(
            "/api/orders",
            json={
                "client_order_id": str(uuid.uuid4()),
                "payment_mode": "ONLINE",
                "items": [{"product_id": product["id"], "quantity": quantity}],
            },
            headers=customer_headers,
        )
        assert response.status_code == 201, response.text
        order = session.get_one(Order, uuid.UUID(response.json()["id"]))
        BillingService(
            session, SqlInvoiceRepository(session), SqlDocumentCounterRepository(session),
            SqlAuditRepository(session), FixedClock(moment), IST,
        ).mark_order_paid(order, actor_id=None)
        session.commit()
        return str(order.id)

    return make


# --- revenue (admin) ---


def test_revenue_splits_direct_and_partner_sales(client, admin, new_partner, new_customer, sale) -> None:
    north, _ = new_partner(full_name="North Resellers", commission_bps=1000)
    _, north_customer_headers = new_customer(partner_id=north["id"])
    _, direct_customer_headers = new_customer()
    sale(north_customer_headers, 100_000, MID_DECEMBER)
    sale(north_customer_headers, 50_000, MID_DECEMBER)
    sale(direct_customer_headers, 30_000, MID_DECEMBER)

    report = client.get("/api/reports/revenue?month=2030-12", headers=admin).json()

    assert report["invoice_count"] == 3
    assert report["total_paise"] == 180_000
    assert report["commission_paise"] == 15_000  # 10% of the partner's 150,000
    assert report["net_paise"] == 165_000
    assert report["direct"] == {"invoice_count": 1, "total_paise": 30_000}
    [north_row] = [partner_sales for partner_sales in report["partners"] if partner_sales["partner_id"] == north["id"]]
    assert north_row == {
        "partner_id": north["id"],
        "partner_name": "North Resellers",
        "invoice_count": 2,
        "total_paise": 150_000,
        "commission_paise": 15_000,
        "net_paise": 135_000,
    }


def test_invoice_at_half_past_midnight_on_the_1st_counts_in_the_new_month(
    client, admin, new_customer, sale
) -> None:
    """Required test: month boundaries follow Indian time, not UTC."""
    _, customer_headers = new_customer()
    sale(customer_headers, 10_000, LAST_MINUTE_OF_DECEMBER_IST)
    sale(customer_headers, 20_000, HALF_PAST_MIDNIGHT_1_JAN_IST)

    december = client.get("/api/reports/revenue?month=2030-12", headers=admin).json()
    january = client.get("/api/reports/revenue?month=2031-01", headers=admin).json()

    assert december["total_paise"] == 10_000
    assert january["total_paise"] == 20_000


def test_unpaid_orders_are_not_revenue(client, admin, new_customer, new_product) -> None:
    _, customer_headers = new_customer()
    product = new_product(price_paise=99_900)
    client.post(
        "/api/orders",
        json={"client_order_id": str(uuid.uuid4()), "payment_mode": "ONLINE",
              "items": [{"product_id": product["id"], "quantity": 1}]},
        headers=customer_headers,
    )

    this_month = datetime.now(UTC).astimezone(IST).strftime("%Y-%m")
    report = client.get(f"/api/reports/revenue?month={this_month}", headers=admin).json()

    assert report["total_paise"] == 0


def test_empty_month_is_all_zeros(client, admin) -> None:
    report = client.get("/api/reports/revenue?month=2099-02", headers=admin).json()

    assert report == {
        "month": "2099-02", "invoice_count": 0, "total_paise": 0, "commission_paise": 0,
        "net_paise": 0, "direct": {"invoice_count": 0, "total_paise": 0}, "partners": [],
    }


@pytest.mark.parametrize("month", ["2030-13", "2030-1", "Dec", ""])
def test_month_must_look_like_yyyy_mm(client, admin, month: str) -> None:
    assert client.get(f"/api/reports/revenue?month={month}", headers=admin).status_code == 422


def test_only_admins_see_revenue(client, new_partner, new_customer) -> None:
    for headers in (new_partner()[1], new_customer()[1]):
        assert client.get("/api/reports/revenue?month=2030-12", headers=headers).status_code == 403


# --- commission (partner, admin) ---


def test_partner_sees_their_month_and_all_time_commission(
    client, admin, new_partner, new_customer, sale
) -> None:
    partner, partner_headers = new_partner(commission_bps=725)
    _, customer_headers = new_customer(partner_id=partner["id"])
    sale(customer_headers, 499_900, MID_DECEMBER)
    sale(customer_headers, 100_000, HALF_PAST_MIDNIGHT_1_JAN_IST)  # January: not in December's lines

    report = client.get("/api/reports/commission?month=2030-12", headers=partner_headers).json()

    assert report["partner_id"] == partner["id"]
    assert report["month_total_paise"] == 36_242  # 7.25% of 4,999.00, rounded down
    assert report["all_time_total_paise"] == 36_242 + 7_250
    [line] = report["entries"]
    assert (line["invoice_total_paise"], line["commission_bps"], line["amount_paise"]) == (499_900, 725, 36_242)
    assert line["invoice_number"].startswith("INV/3031/")


def test_entries_keep_the_rate_they_were_written_with(client, admin, new_partner, new_customer, sale) -> None:
    partner, partner_headers = new_partner(commission_bps=1000)
    _, customer_headers = new_customer(partner_id=partner["id"])
    sale(customer_headers, 100_000, MID_DECEMBER)
    client.patch(f"/api/partners/{partner['id']}/commission", json={"commission_bps": 500}, headers=admin)
    sale(customer_headers, 100_000, MID_DECEMBER)

    entries = client.get("/api/reports/commission?month=2030-12", headers=partner_headers).json()["entries"]

    assert sorted((entry["commission_bps"], entry["amount_paise"]) for entry in entries) == [
        (500, 5_000), (1000, 10_000),
    ]


def test_partner_cannot_ask_for_another_partner(client, new_partner) -> None:
    other_partner, _ = new_partner()
    _, headers = new_partner()

    response = client.get(f"/api/reports/commission?month=2030-12&partner_id={other_partner['id']}", headers=headers)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "PARTNER_ID_NOT_ALLOWED"


def test_admin_chooses_a_partner(client, admin, new_partner, new_customer, sale) -> None:
    partner, _ = new_partner(full_name="South Resellers", commission_bps=1000)
    _, customer_headers = new_customer(partner_id=partner["id"])
    sale(customer_headers, 100_000, MID_DECEMBER)

    without_partner_response = client.get("/api/reports/commission?month=2030-12", headers=admin)
    chosen_partner_response = client.get(f"/api/reports/commission?month=2030-12&partner_id={partner['id']}", headers=admin)
    unknown_partner_response = client.get(f"/api/reports/commission?month=2030-12&partner_id={uuid.uuid4()}", headers=admin)

    assert (without_partner_response.status_code, without_partner_response.json()["error"]["code"]) == (422, "PARTNER_ID_REQUIRED")
    assert chosen_partner_response.json()["partner_name"] == "South Resellers"
    assert chosen_partner_response.json()["month_total_paise"] == 10_000
    assert unknown_partner_response.status_code == 404


def test_customers_cannot_see_commission(client, new_customer) -> None:
    assert client.get("/api/reports/commission?month=2030-12", headers=new_customer()[1]).status_code == 403


# --- spend (customer) ---


def test_customer_spend_and_products_bought(client, admin, new_customer, new_product, sale) -> None:
    _, customer_headers = new_customer()
    _, someone_else_headers = new_customer()
    backup = new_product(name="Cloud Backup", price_paise=100_000)
    mail = new_product(name="Email Hosting", price_paise=20_000)
    sale(customer_headers, 0, MID_DECEMBER, quantity=2, product=backup)
    sale(customer_headers, 0, HALF_PAST_MIDNIGHT_1_JAN_IST, quantity=1, product=backup)
    sale(customer_headers, 0, MID_DECEMBER, quantity=3, product=mail)
    sale(someone_else_headers, 0, MID_DECEMBER, quantity=5, product=backup)  # not theirs

    report = client.get("/api/reports/spend", headers=customer_headers).json()

    assert report["invoice_count"] == 3
    assert report["total_spent_paise"] == 3 * 100_000 + 3 * 20_000
    assert [(product["product_name"], product["quantity"], product["total_paise"]) for product in report["products"]] == [
        ("Cloud Backup", 3, 300_000),
        ("Email Hosting", 3, 60_000),
    ]


def test_renamed_product_shows_its_latest_name(client, admin, new_customer, new_product, sale) -> None:
    _, customer_headers = new_customer()
    product = new_product(name="Cloud Backup", price_paise=100_000)
    sale(customer_headers, 0, MID_DECEMBER, product=product)
    client.patch(f"/api/products/{product['id']}", json={"name": "Cloud Backup Pro"}, headers=admin)
    sale(customer_headers, 0, HALF_PAST_MIDNIGHT_1_JAN_IST, product=product | {"name": "Cloud Backup Pro"})

    [line] = client.get("/api/reports/spend", headers=customer_headers).json()["products"]

    assert (line["product_name"], line["quantity"]) == ("Cloud Backup Pro", 2)


def test_new_customer_has_spent_nothing(client, new_customer) -> None:
    report = client.get("/api/reports/spend", headers=new_customer()[1]).json()

    assert report == {"month": None, "invoice_count": 0, "total_spent_paise": 0, "products": []}


def test_monthly_spend_counts_only_that_month(client, new_customer, new_product, sale) -> None:
    _, customer_headers = new_customer()
    backup = new_product(name="Cloud Backup", price_paise=100_000)
    mail = new_product(name="Email Hosting", price_paise=20_000)
    sale(customer_headers, 0, MID_DECEMBER, quantity=2, product=backup)
    sale(customer_headers, 0, LAST_MINUTE_OF_DECEMBER_IST, quantity=1, product=mail)
    sale(customer_headers, 0, HALF_PAST_MIDNIGHT_1_JAN_IST, quantity=1, product=backup)  # January

    december = client.get("/api/reports/spend?month=2030-12", headers=customer_headers).json()
    january = client.get("/api/reports/spend?month=2031-01", headers=customer_headers).json()
    all_time = client.get("/api/reports/spend", headers=customer_headers).json()

    assert december["month"] == "2030-12"
    assert (december["invoice_count"], december["total_spent_paise"]) == (2, 220_000)
    assert [(product["product_name"], product["quantity"]) for product in december["products"]] == [
        ("Cloud Backup", 2), ("Email Hosting", 1),
    ]
    # 00:30 IST on 1 January is still 31 December in UTC, but it belongs to January.
    assert (january["invoice_count"], january["total_spent_paise"]) == (1, 100_000)
    assert (all_time["invoice_count"], all_time["total_spent_paise"]) == (3, 320_000)


def test_monthly_spend_is_still_only_your_own(client, new_customer, new_product, sale) -> None:
    _, customer_headers = new_customer()
    _, someone_else_headers = new_customer()
    sale(someone_else_headers, 100_000, MID_DECEMBER)

    report = client.get("/api/reports/spend?month=2030-12", headers=customer_headers).json()

    assert (report["invoice_count"], report["total_spent_paise"]) == (0, 0)


@pytest.mark.parametrize("month", ["2030-13", "Dec", "2030/12"])
def test_monthly_spend_month_must_look_like_yyyy_mm(client, new_customer, month: str) -> None:
    response = client.get(f"/api/reports/spend?month={month}", headers=new_customer()[1])

    assert response.status_code == 422


def test_only_customers_have_a_spend_report(client, admin, new_partner) -> None:
    assert client.get("/api/reports/spend", headers=admin).status_code == 403
    assert client.get("/api/reports/spend", headers=new_partner()[1]).status_code == 403
