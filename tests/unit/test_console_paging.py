"""Console paging: 50 rows at a time, and reaching rows on later pages."""

import json

import httpx2 as httpx
import pytest

from console.api import ApiClient
from console.shell import CloudexShell

PRODUCTS = [
    {"id": f"prod-{number}", "name": f"Product {number:03d}", "price_paise": 100 * number,
     "payment_modes": ["ONLINE"], "is_archived": False}
    for number in range(1, 121)
]
PARTNERS = [
    {"id": f"part-{number}", "full_name": f"Partner {number:03d}", "email": f"p{number}@example.com",
     "commission_bps": 1000, "customer_count": 0, "address": "1 Street"}
    for number in range(1, 61)
]
CUSTOMERS = [
    {"id": f"cust-{number}", "full_name": f"Customer {number:03d}", "email": f"c{number}@example.com",
     "billing_address": "1 Street", "partner_id": None, "partner_name": None}
    for number in range(1, 61)
]
ORDER = {"id": "o1", "number": "ORD/000001", "status": "PENDING_APPROVAL", "total_paise": 100}


class PagingServer:
    """Serves the lists a page at a time, as the API does."""

    def __init__(self, products: list[dict] = PRODUCTS) -> None:
        self.lists = {"/api/products": products, "/api/partners": PARTNERS, "/api/customers": CUSTOMERS}
        self.offsets: list[int] = []
        self.posted: list[tuple[str, dict]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET":
            limit, offset = int(request.url.params["limit"]), int(request.url.params["offset"])
            assert limit == 50
            self.offsets.append(offset)
            return httpx.Response(200, json=self.lists[path][offset:offset + limit])
        body = json.loads(request.content) if request.content else {}
        self.posted.append((path, body))
        if path == "/api/orders":
            return httpx.Response(201, json=ORDER)
        if path == "/api/customers":
            return httpx.Response(201, json=CUSTOMERS[0] | body)
        return httpx.Response(200, json=PRODUCTS[0])


def build_shell_as(role: str, server: PagingServer) -> CloudexShell:
    api = ApiClient("http://test", transport=httpx.MockTransport(server))
    api.role, api.email = role, f"{role.lower()}@example.com"
    return CloudexShell(api)


def type_in(monkeypatch: pytest.MonkeyPatch, answers: list[str]) -> list[str]:
    asked: list[str] = []
    replies = iter(answers)
    monkeypatch.setattr("builtins.input", lambda question: asked.append(question) or next(replies))
    return asked


# --- lists ---


@pytest.mark.parametrize(
    ("command", "first_page_note"),
    [
        ("product list", "Showing products 1-50. Type 'product list --page 2' for more."),
        ("product list --all", "Showing products 1-50. Type 'product list --all --page 2' for more."),
        ("partner list", "Showing partners 1-50. Type 'partner list --page 2' for more."),
        ("customer list", "Showing customers 1-50. Type 'customer list --page 2' for more."),
    ],
)
def test_lists_show_one_page_at_a_time(command: str, first_page_note: str, capsys) -> None:
    server = PagingServer()
    shell = build_shell_as("ADMIN", server)

    shell.onecmd(command)
    first_output = capsys.readouterr().out
    shell.onecmd(f"{command} --page 2")
    second_output = capsys.readouterr().out

    assert server.offsets == [0, 50]
    assert first_page_note in first_output
    assert " 050 " in first_output and " 051 " not in first_output
    assert " 051 " in second_output and " 050 " not in second_output


def test_row_numbers_belong_to_the_page_last_shown() -> None:
    server = PagingServer()
    shell = build_shell_as("ADMIN", server)

    shell.onecmd("product list --page 2")
    shell.onecmd("product archive 3")

    assert server.posted == [("/api/products/prod-53/archive", {})]


@pytest.mark.parametrize("command", ["product list", "partner list", "customer list"])
def test_a_page_past_the_end_says_so(command: str, capsys) -> None:
    build_shell_as("ADMIN", PagingServer()).onecmd(f"{command} --page 9")

    assert "on page 9." in capsys.readouterr().out


@pytest.mark.parametrize(
    ("command", "message"),
    [
        ("product list --page 0", "Page must be a number from 1"),
        ("product list --status paid", "Unknown option '--status'. Use --all or --page."),
        ("partner list --all", "Unknown option '--all'. Use --page."),
        ("customer list --page", "Page must be a number from 1"),
    ],
)
def test_bad_options_are_explained(command: str, message: str, capsys) -> None:
    server = PagingServer()

    build_shell_as("ADMIN", server).onecmd(command)

    assert message in capsys.readouterr().out
    assert server.offsets == []


# --- choosing a row from a later page ---


def test_order_can_hold_products_from_different_pages(monkeypatch, capsys) -> None:
    server = PagingServer()
    asked = type_in(monkeypatch, ["1", "2", "n", "1", "3", "p", "2", "", "", "y"])

    build_shell_as("CUSTOMER", server).onecmd("order place")

    [(_, body)] = server.posted
    assert body["items"] == [
        {"product_id": "prod-1", "quantity": 2},
        {"product_id": "prod-51", "quantity": 3},
        {"product_id": "prod-2", "quantity": 1},
    ]
    assert asked[0] == "  Product number (n: next page): "
    assert "  Product number (n: next page, p: previous page): " in asked
    output = capsys.readouterr().out
    assert "Product 051" in output.split("Order summary")[1]
    assert "product list --page" not in output  # that command can't be typed at this question


def test_choosing_a_row_can_turn_the_page(monkeypatch) -> None:
    server = PagingServer()
    asked = type_in(monkeypatch, ["n", "N", "20"])

    build_shell_as("ADMIN", server).onecmd("product archive")

    assert server.posted == [("/api/products/prod-120/archive", {})]
    assert asked[-1] == "Row number (p: previous page): "  # the last page has no next one


def test_new_customer_can_get_a_partner_from_page_two(monkeypatch) -> None:
    server = PagingServer()
    monkeypatch.setattr("console.shell.getpass.getpass", lambda _: "Secret123")
    type_in(monkeypatch, ["Asha Rao", "asha@example.com", "7 Lake View", "n", "10"])

    build_shell_as("ADMIN", server).onecmd("customer add")

    assert server.posted[0][1]["partner_id"] == "part-60"


def test_an_empty_last_page_leads_back(monkeypatch, capsys) -> None:
    server = PagingServer(products=PRODUCTS[:50])  # exactly one full page
    type_in(monkeypatch, ["n", "1", "p", "50"])

    build_shell_as("ADMIN", server).onecmd("product archive")

    output = capsys.readouterr().out
    assert "No products on page 2." in output
    assert "This page is empty. Type p for the previous page." in output
    assert server.posted == [("/api/products/prod-50/archive", {})]
