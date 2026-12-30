"""Required concurrency tests.

1. Many invoices at the same moment get unique, gap-free numbers.
2. The same payment callback delivered many times at once gives one invoice
   and one commission entry.

Unlike other tests, these need real, separate connections that commit, so they
create their own data, use their own financial year (2090-91) and delete
everything they made afterwards.
"""

import json
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, create_engine, delete, select
from sqlalchemy.orm import Session

from app.adapters.clock import FixedClock
from app.adapters.signing import create_signature
from app.db.models import (
    AuditLog,
    CommissionEntry,
    Customer,
    DocumentCounter,
    Invoice,
    InvoiceItem,
    Order,
    OrderItem,
    Partner,
    PaymentEvent,
    Product,
    User,
)
from app.repositories.audit import SqlAuditRepository
from app.repositories.invoices import SqlDocumentCounterRepository, SqlInvoiceRepository
from app.repositories.orders import SqlOrderRepository
from app.repositories.payments import SqlPaymentEventRepository
from app.services.billing import BillingService
from app.services.payments import PaymentService

SECRET = "concurrency-test-webhook-secret-long"
IST = ZoneInfo("Asia/Kolkata")


def build_billing_service(session: Session) -> BillingService:
    return BillingService(
        session,
        SqlInvoiceRepository(session),
        SqlDocumentCounterRepository(session),
        SqlAuditRepository(session),
        FixedClock(YEAR_2090),
        IST,
    )


def run_together(count: int, task) -> list[BaseException]:
    """Start `count` threads at the same moment; return any errors they raised."""
    start_together = threading.Barrier(count)
    errors: list[BaseException] = []
    lock = threading.Lock()

    def run(thread_index: int) -> None:
        try:
            start_together.wait()
            task(thread_index)
        except BaseException as error:  # collected and reported by the test
            with lock:
                errors.append(error)

    threads = [threading.Thread(target=run, args=(thread_index,)) for thread_index in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return errors

PARALLEL = 50
YEAR_2090 = datetime(2090, 6, 1, 6, 0, tzinfo=UTC)  # financial year 2090-91
PERIOD = "2090-91"


@pytest.fixture
def concurrent_engine(engine: Engine) -> Iterator[Engine]:
    """Enough connections for every thread to have its own."""
    large_pool_engine = create_engine(engine.url, pool_size=10, max_overflow=PARALLEL)
    yield large_pool_engine
    large_pool_engine.dispose()


@pytest.fixture
def committed_orders(concurrent_engine: Engine) -> Iterator[list[uuid.UUID]]:
    """PARALLEL unpaid orders, committed for real, removed again afterwards."""
    unique_suffix = uuid.uuid4().hex[:8]
    with Session(concurrent_engine) as session:
        session.execute(delete(DocumentCounter).where(DocumentCounter.period == PERIOD))
        user = User(
            email=f"concurrency-{unique_suffix}@example.com", password_hash="x", full_name="Load Test", role="CUSTOMER"
        )
        customer = Customer(user=user, billing_address="1 Test Street")
        product = Product(name=f"Load Test {unique_suffix}", price_paise=100, allows_online=True, allows_offline=False)
        session.add_all([user, customer, product])
        session.flush()
        orders = [
            Order(
                customer_id=customer.id,
                client_order_id=uuid.uuid4(),
                payment_mode="ONLINE",
                status="PENDING_PAYMENT",
                total_paise=100,
                items=[OrderItem(product_id=product.id, product_name=product.name, unit_price_paise=100, quantity=1)],
            )
            for _ in range(PARALLEL)
        ]
        session.add_all(orders)
        session.commit()
        order_ids = [order.id for order in orders]
        user_id, customer_id, product_id = user.id, customer.id, product.id

    yield order_ids

    with Session(concurrent_engine) as session:
        invoice_ids = select(Invoice.id).where(Invoice.order_id.in_(order_ids))
        session.execute(delete(CommissionEntry).where(CommissionEntry.invoice_id.in_(invoice_ids)))
        session.execute(delete(InvoiceItem).where(InvoiceItem.invoice_id.in_(invoice_ids)))
        session.execute(delete(Invoice).where(Invoice.order_id.in_(order_ids)))
        session.execute(delete(AuditLog).where(AuditLog.entity_id.in_(order_ids)))
        session.execute(delete(OrderItem).where(OrderItem.order_id.in_(order_ids)))
        session.execute(delete(Order).where(Order.id.in_(order_ids)))
        session.execute(delete(Customer).where(Customer.id == customer_id))
        session.execute(delete(User).where(User.id == user_id))
        session.execute(delete(Product).where(Product.id == product_id))
        session.execute(delete(DocumentCounter).where(DocumentCounter.period == PERIOD))
        session.commit()


def test_simultaneous_invoices_get_unique_gap_free_numbers(
    concurrent_engine: Engine, committed_orders: list[uuid.UUID]
) -> None:
    numbers: list[str] = []
    lock = threading.Lock()

    def pay(thread_index: int) -> None:
        with Session(concurrent_engine) as session:
            order = session.get_one(Order, committed_orders[thread_index], with_for_update=True)
            invoice = build_billing_service(session).mark_order_paid(order, actor_id=None)
            session.commit()
            with lock:
                numbers.append(invoice.number)

    errors = run_together(PARALLEL, pay)

    assert errors == []
    assert sorted(numbers) == [f"INV/9091/{number:06d}" for number in range(1, PARALLEL + 1)]


DELIVERIES = 20


@pytest.fixture
def committed_partner_order(concurrent_engine: Engine) -> Iterator[Order]:
    """One online order of a partner's customer, committed for real, removed afterwards."""
    unique_suffix = uuid.uuid4().hex[:8]
    with Session(concurrent_engine, expire_on_commit=False) as session:
        session.execute(delete(DocumentCounter).where(DocumentCounter.period == PERIOD))
        partner_user = User(
            email=f"p-{unique_suffix}@example.com", password_hash="x", full_name="Partner", role="PARTNER"
        )
        partner = Partner(user=partner_user, commission_bps=1000, address="1 Partner Street")
        customer_user = User(
            email=f"c-{unique_suffix}@example.com", password_hash="x", full_name="Customer", role="CUSTOMER"
        )
        product = Product(
            name=f"Callback Test {unique_suffix}", price_paise=499_900, allows_online=True, allows_offline=False
        )
        session.add_all([partner_user, partner, customer_user, product])
        session.flush()
        customer = Customer(user=customer_user, partner_id=partner.id, billing_address="1 Test Street")
        session.add(customer)
        session.flush()
        order = Order(
            customer_id=customer.id,
            partner_id=partner.id,
            client_order_id=uuid.uuid4(),
            payment_mode="ONLINE",
            status="PENDING_PAYMENT",
            total_paise=499_900,
            payment_reference=f"pay_{unique_suffix}",
            items=[OrderItem(product_id=product.id, product_name=product.name, unit_price_paise=499_900, quantity=1)],
        )
        session.add(order)
        session.commit()
        created_ids = (order.id, customer.id, partner.id, customer_user.id, partner_user.id, product.id)

    yield order

    order_id, customer_id, partner_id, customer_user_id, partner_user_id, product_id = created_ids
    with Session(concurrent_engine) as session:
        invoice_ids = select(Invoice.id).where(Invoice.order_id == order_id)
        session.execute(delete(CommissionEntry).where(CommissionEntry.invoice_id.in_(invoice_ids)))
        session.execute(delete(InvoiceItem).where(InvoiceItem.invoice_id.in_(invoice_ids)))
        session.execute(delete(Invoice).where(Invoice.order_id == order_id))
        session.execute(delete(PaymentEvent).where(PaymentEvent.order_id == order_id))
        session.execute(delete(AuditLog).where(AuditLog.entity_id == order_id))
        session.execute(delete(OrderItem).where(OrderItem.order_id == order_id))
        session.execute(delete(Order).where(Order.id == order_id))
        session.execute(delete(Customer).where(Customer.id == customer_id))
        session.execute(delete(Partner).where(Partner.id == partner_id))
        session.execute(delete(User).where(User.id.in_([customer_user_id, partner_user_id])))
        session.execute(delete(Product).where(Product.id == product_id))
        session.execute(delete(DocumentCounter).where(DocumentCounter.period == PERIOD))
        session.commit()


def test_same_callback_many_times_at_once_gives_one_invoice_and_one_commission(
    concurrent_engine: Engine, committed_partner_order: Order
) -> None:
    order = committed_partner_order
    body = json.dumps(
        {"event_id": f"evt_{uuid.uuid4().hex}", "payment_reference": order.payment_reference, "status": "SUCCEEDED"}
    ).encode()
    signature = create_signature(body, SECRET)
    results: list[str] = []
    lock = threading.Lock()

    def deliver(_: int) -> None:
        with Session(concurrent_engine) as session:
            service = PaymentService(
                session,
                SqlOrderRepository(session),
                SqlPaymentEventRepository(session),
                build_billing_service(session),
                SqlAuditRepository(session),
                SECRET,
            )
            result = service.handle_callback(body, signature)
            with lock:
                results.append(result.result)

    errors = run_together(DELIVERIES, deliver)

    assert errors == []
    assert sorted(results) == ["DUPLICATE"] * (DELIVERIES - 1) + ["PROCESSED"]
    with Session(concurrent_engine) as session:
        invoices = session.scalars(select(Invoice).where(Invoice.order_id == order.id)).all()
        assert len(invoices) == 1
        commissions = session.scalars(
            select(CommissionEntry).where(CommissionEntry.invoice_id == invoices[0].id)
        ).all()
        assert [commission.amount_paise for commission in commissions] == [49_990]
        events = session.scalars(select(PaymentEvent).where(PaymentEvent.order_id == order.id)).all()
        assert len(events) == 1
        assert session.get_one(Order, order.id).status == "PAID"
