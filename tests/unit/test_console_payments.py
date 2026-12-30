"""Console: paying through the simulated gateway, re-ordering, invoices."""

import json

import httpx2 as httpx
import pytest

from console.api import ApiClient
from console.formatting import ASCII
from console.invoice_page import build_invoice_page
from console.shell import CloudexShell

WAITING = {
    "id": "o1", "number": "ORD/000007", "status": "PENDING_PAYMENT", "payment_mode": "ONLINE",
    "total_paise": 499_900, "customer_name": "Ravi Kumar", "partner_name": None,
    "created_at": "2026-12-26T08:35:00Z", "updated_at": "2026-12-26T08:35:00Z",
    "payment_reference": "pay_abc",
    "items": [{"product_id": "p1", "product_name": "Cloud Backup", "unit_price_paise": 499_900,
               "quantity": 1, "line_total_paise": 499_900}],
}
INVOICE = {
    "id": "i1", "number": "INV/2627/000001", "order_id": "o1", "order_number": "ORD/000007",
    "issued_at": "2026-12-26T08:40:00Z", "total_paise": 499_900, "billing_name": "Ravi Kumar",
    "billing_email": "ravi@example.com", "billing_address": "12 MG Road, Bengaluru",
    "partner_name": "North Resellers", "items": WAITING["items"],
}


class FakeServer:
    def __init__(self, outcome: str = "PAID", new_total: int = 499_900) -> None:
        self.sent: list[tuple[str, str, dict]] = []
        self.outcome = outcome
        self.new_total = new_total

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else dict(request.url.params)
        path = request.url.path
        self.sent.append((request.method, path, body))
        if path == "/api/fake-gateway/pay":
            paid = self.outcome == "PAID"
            return httpx.Response(200, json={
                "result": "PROCESSED", "order_id": body["order_id"], "order_status": self.outcome,
                "invoice_number": "INV/2627/000001" if paid else None,
            })
        if path == "/api/orders" and request.method == "POST":
            return httpx.Response(201, json=WAITING | {"id": "o2", "number": "ORD/000008", "total_paise": self.new_total})
        if path == "/api/orders":
            return httpx.Response(200, json=[WAITING])
        if path.startswith("/api/orders/"):
            return httpx.Response(200, json=WAITING)
        if path == "/api/invoices":
            return httpx.Response(200, json=[INVOICE])
        if path.startswith("/api/invoices/"):
            return httpx.Response(200, json=INVOICE)
        return httpx.Response(200, json=[])


def build_shell_as(role: str, server: FakeServer) -> CloudexShell:
    api = ApiClient("http://test", transport=httpx.MockTransport(server))
    api.role, api.email = role, f"{role.lower()}@example.com"
    return CloudexShell(api)


def type_in(monkeypatch, answers: list[str]) -> list[str]:
    asked: list[str] = []
    replies = iter(answers)
    monkeypatch.setattr("builtins.input", lambda question: asked.append(question) or next(replies))
    return asked


def get_calls(server: FakeServer, method: str, path: str) -> list[dict]:
    return [body for sent_method, sent_path, body in server.sent if (sent_method, sent_path) == (method, path)]


# --- order pay ---


def test_pay_lists_only_orders_waiting_for_payment(monkeypatch, capsys) -> None:
    server = FakeServer()
    type_in(monkeypatch, ["1", "y", "success"])

    build_shell_as("CUSTOMER", server).onecmd("order pay")

    assert get_calls(server, "GET", "/api/orders")[0]["status"] == "PENDING_PAYMENT"
    assert get_calls(server, "POST", "/api/fake-gateway/pay") == [{"order_id": "o1", "outcome": "SUCCEEDED"}]
    assert "Paid ORD/000007. Invoice INV/2627/000001 created." in capsys.readouterr().out


def test_unrecognised_result_is_asked_again(monkeypatch, capsys) -> None:
    server = FakeServer()
    type_in(monkeypatch, ["1", "y", "maybe", "s"])

    build_shell_as("CUSTOMER", server).onecmd("order pay")

    assert "Type success or fail." in capsys.readouterr().out
    assert get_calls(server, "POST", "/api/fake-gateway/pay")[0]["outcome"] == "SUCCEEDED"


def test_failed_payment_can_be_placed_again_to_pay_later(monkeypatch, capsys) -> None:
    server = FakeServer(outcome="FAILED")
    asked = type_in(monkeypatch, ["1", "y", "fail", "y"])

    build_shell_as("CUSTOMER", server).onecmd("order pay")

    output = capsys.readouterr().out
    assert "Payment failed for ORD/000007." in output
    assert asked[-1] == "Place this order again and pay later? (y/n): "
    [new_order] = get_calls(server, "POST", "/api/orders")
    assert new_order["items"] == [{"product_id": "p1", "quantity": 1}]
    assert new_order["payment_mode"] == "ONLINE"
    assert "Placed ORD/000008 again. It is waiting for payment. Pay it later with: order pay" in output
    assert len(get_calls(server, "POST", "/api/fake-gateway/pay")) == 1  # no automatic second attempt
    assert "total changed" not in output


def test_reorder_warns_when_prices_changed(monkeypatch, capsys) -> None:
    server = FakeServer(outcome="FAILED", new_total=549_900)
    type_in(monkeypatch, ["1", "y", "fail", "y"])

    build_shell_as("CUSTOMER", server).onecmd("order pay")

    assert "the total changed from Rs 4,999.00 to Rs 5,499.00" in capsys.readouterr().out


def test_declining_to_reorder_orders_nothing(monkeypatch, capsys) -> None:
    server = FakeServer(outcome="FAILED")
    type_in(monkeypatch, ["1", "y", "fail", "n"])

    build_shell_as("CUSTOMER", server).onecmd("order pay")

    assert get_calls(server, "POST", "/api/orders") == []
    assert "Nothing else was ordered." in capsys.readouterr().out


def test_not_confirming_pays_nothing(monkeypatch, capsys) -> None:
    server = FakeServer()
    type_in(monkeypatch, ["1", "n"])

    build_shell_as("CUSTOMER", server).onecmd("order pay")

    assert get_calls(server, "POST", "/api/fake-gateway/pay") == []
    assert "Nothing was changed." in capsys.readouterr().out


def test_row_that_is_not_waiting_for_payment_is_caught_locally(capsys) -> None:
    server = FakeServer()
    shell = build_shell_as("CUSTOMER", server)
    shell._last_orders = [WAITING | {"status": "PENDING_APPROVAL", "number": "ORD/000004"}]

    shell.onecmd("order pay 1")

    assert "ORD/000004 is not waiting for online payment." in capsys.readouterr().out
    assert get_calls(server, "POST", "/api/fake-gateway/pay") == []


# --- "Pay it now?" after placing ---


PRODUCTS = [{"id": "p1", "name": "Cloud Backup", "price_paise": 499_900, "payment_modes": ["ONLINE"], "is_archived": False}]


def build_placing_server(outcome: str = "PAID") -> FakeServer:
    server = FakeServer(outcome=outcome)
    original = server.__call__

    class Server(FakeServer):
        def __call__(self, request):
            if request.url.path == "/api/products":
                return httpx.Response(200, json=PRODUCTS)
            return original(request)

    wrapped = Server(outcome=outcome)
    wrapped.sent = server.sent
    return wrapped


def test_pay_now_after_placing(monkeypatch, capsys) -> None:
    server = build_placing_server()
    type_in(monkeypatch, ["1", "", "", "y", "y", "success"])

    build_shell_as("CUSTOMER", server).onecmd("order place")

    assert get_calls(server, "POST", "/api/fake-gateway/pay")[0]["order_id"] == "o2"
    assert "Paid ORD/000008" in capsys.readouterr().out


def test_pay_later_after_placing(monkeypatch, capsys) -> None:
    server = build_placing_server()
    type_in(monkeypatch, ["1", "", "", "y", "n"])

    build_shell_as("CUSTOMER", server).onecmd("order place")

    assert get_calls(server, "POST", "/api/fake-gateway/pay") == []
    assert "ORD/000008 is waiting for payment. Pay it later with: order pay" in capsys.readouterr().out


# --- invoices ---


def test_invoice_list_columns_follow_the_role(capsys) -> None:
    for role, has_customer, has_partner in [("CUSTOMER", False, False), ("PARTNER", True, False), ("ADMIN", True, True)]:
        build_shell_as(role, FakeServer()).onecmd("invoices")
        header = capsys.readouterr().out.splitlines()[1]
        assert ("Customer" in header) is has_customer, role
        assert ("Partner" in header) is has_partner, role


def test_invoice_show_prints_the_page(capsys) -> None:
    shell = build_shell_as("CUSTOMER", FakeServer())

    shell.onecmd("invoices")
    shell.onecmd("invoice show 1")

    output = capsys.readouterr().out
    for text in ["INVOICE", "INV/2627/000001", "ORD/000007", "Billed to", "ravi@example.com",
                 "12 MG Road, Bengaluru", "Sold through", "North Resellers", "Total", "Rs 4,999.00"]:
        assert text in output, text
    assert "commission" not in output.lower()


def test_invoice_list_has_no_status_option(capsys) -> None:
    server = FakeServer()

    build_shell_as("ADMIN", server).onecmd("invoice list --status paid")

    assert "Unknown option '--status'. Use --page." in capsys.readouterr().out
    assert server.sent == []


# --- the invoice page itself ---


def test_invoice_page_layout() -> None:
    page = build_invoice_page(INVOICE, ASCII).splitlines()

    assert all(len(line) == 70 for line in page)  # a fixed-width page
    assert page[0] == "+" + "-" * 68 + "+"
    assert "INVOICE" in page[2] and page[2].strip("| ").startswith("INVOICE")
    assert any("Cloudex" in line and "Invoice  INV/2627/000001" in line for line in page)
    assert any("Billed to" in line and "Sold through" in line for line in page)
    total_line = next(line for line in page if "Total" in line)
    assert total_line.rstrip("| ").endswith("Rs 4,999.00")  # amount right-aligned under Amount


def test_direct_sale_has_no_sold_through_block() -> None:
    page = build_invoice_page(INVOICE | {"partner_name": None}, ASCII)

    assert "Sold through" not in page
    assert "-" * 64 in page  # separators are still there; just no partner block


def test_long_text_wraps_inside_the_page() -> None:
    long_address = "Flat 402, Sunrise Apartments, 12th Cross, MG Road, Bengaluru 560001"
    long_name = "Email Hosting 12 months with priority support and archiving"
    invoice = INVOICE | {
        "billing_address": long_address,
        "items": [{**INVOICE["items"][0], "product_name": long_name}],
    }

    page = build_invoice_page(invoice, ASCII).splitlines()

    assert all(len(line) == 70 for line in page)
    assert "Bengaluru 560001" in "\n".join(page) and "archiving" in "\n".join(page)


# --- help ---


def test_help_has_invoices_for_everyone_and_pay_for_customers(capsys) -> None:
    build_shell_as("CUSTOMER", FakeServer()).onecmd("help")
    customer_output = capsys.readouterr().out
    build_shell_as("ADMIN", FakeServer()).onecmd("help orders")
    admin_orders = capsys.readouterr().out

    assert "invoices" in customer_output and "list, show" in customer_output
    assert "pay" in customer_output
    assert "order pay" not in admin_orders
