"""Required test: many invoices at the same moment get unique, gap-free numbers.

Unlike other tests, this one needs real, separate connections that commit, so it
creates its own data, uses its own financial year (2090-91) and deletes
everything it made afterwards.
"""

import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, create_engine, delete, select
from sqlalchemy.orm import Session

from app.adapters.clock import FixedClock
from app.db.models import (
    AuditLog,
    CommissionEntry,
    Customer,
    DocumentCounter,
    Invoice,
    InvoiceItem,
    Order,
    OrderItem,
    Product,
    User,
)
from app.repositories.audit import SqlAuditRepository
from app.repositories.invoices import SqlDocumentCounterRepository, SqlInvoiceRepository
from app.services.billing import BillingService

PARALLEL = 50
YEAR_2090 = datetime(2090, 6, 1, 6, 0, tzinfo=UTC)  # financial year 2090-91
PERIOD = "2090-91"


@pytest.fixture
def concurrent_engine(engine: Engine) -> Iterator[Engine]:
    """Enough connections for every thread to have its own."""
    concurrent = create_engine(engine.url, pool_size=10, max_overflow=PARALLEL)
    yield concurrent
    concurrent.dispose()


@pytest.fixture
def committed_orders(concurrent_engine: Engine) -> Iterator[list[uuid.UUID]]:
    """PARALLEL unpaid orders, committed for real, removed again afterwards."""
    tag = uuid.uuid4().hex[:8]
    with Session(concurrent_engine) as session:
        session.execute(delete(DocumentCounter).where(DocumentCounter.period == PERIOD))
        user = User(email=f"concurrency-{tag}@example.com", password_hash="x", full_name="Load Test", role="CUSTOMER")
        customer = Customer(user=user, billing_address="1 Test Street")
        product = Product(name=f"Load Test {tag}", price_paise=100, allows_online=True, allows_offline=False)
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
    start_together = threading.Barrier(PARALLEL)
    numbers: list[str] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def pay(order_id: uuid.UUID) -> None:
        try:
            with Session(concurrent_engine) as session:
                start_together.wait()  # all threads begin at the same moment
                order = session.get_one(Order, order_id, with_for_update=True)
                billing = BillingService(
                    session,
                    SqlInvoiceRepository(session),
                    SqlDocumentCounterRepository(session),
                    SqlAuditRepository(session),
                    FixedClock(YEAR_2090),
                    ZoneInfo("Asia/Kolkata"),
                )
                invoice = billing.mark_paid(order, actor_id=None)
                session.commit()
                with lock:
                    numbers.append(invoice.number)
        except BaseException as error:  # collected and reported below
            with lock:
                errors.append(error)

    threads = [threading.Thread(target=pay, args=(order_id,)) for order_id in committed_orders]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    assert sorted(numbers) == [f"INV/9091/{n:06d}" for n in range(1, PARALLEL + 1)]
