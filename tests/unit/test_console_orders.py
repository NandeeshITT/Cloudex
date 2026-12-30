"""Console order commands, against a fake API."""

import json

import httpx2 as httpx
import pytest

from console.api import ApiClient
from console.formatting import format_time
from console.shell import CloudexShell

PRODUCTS = [
    {"id": "both", "name": "Cloud Backup", "price_paise": 499_900, "payment_modes": ["ONLINE", "OFFLINE"], "is_archived": False},
    {"id": "online", "name": "Email Hosting", "price_paise": 119_900, "payment_modes": ["ONLINE"], "is_archived": False},
    {"id": "offline", "name": "Dedicated Server", "price_paise": 1_250_000, "payment_modes": ["OFFLINE"], "is_archived": False},
]
ORDER = {
    "id": "o1", "number": "ORD/000007", "status": "PENDING_APPROVAL", "payment_mode": "OFFLINE",
    "total_paise": 499_900, "customer_name": "Ravi Kumar", "partner_name": None,
    "created_at": "2026-12-26T08:35:00Z", "updated_at": "2026-12-26T08:35:00Z",
    "payment_reference": None,
    "items": [{"product_id": "both", "product_name": "Cloud Backup", "unit_price_paise": 499_900,
               "quantity": 1, "line_total_paise": 499_900}],
}


class FakeServer:
    def __init__(self, fail_first_post: bool = False) -> None:
        self.sent: list[tuple[str, str, dict]] = []
        self.fail_first_post = fail_first_post

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        self.sent.append((request.method, request.url.path, body or dict(request.url.params)))
        if request.url.path == "/api/products":
            return httpx.Response(200, json=PRODUCTS)
        if request.method == "GET" and request.url.path == "/api/orders":
            return httpx.Response(200, json=[ORDER])
        if request.method == "POST" and request.url.path == "/api/orders":
            if self.fail_first_post:
                self.fail_first_post = False
                raise httpx.ConnectError("connection dropped", request=request)
            return httpx.Response(201, json=ORDER | {"status": "PENDING_PAYMENT", "total_paise": 1_119_700})
        if request.url.path.endswith("/cancel"):
            return httpx.Response(200, json=ORDER | {"status": "CANCELLED"})
        return httpx.Response(200, json=ORDER)


def build_shell_as(role: str, server: FakeServer | None = None) -> tuple[CloudexShell, FakeServer]:
    server = server or FakeServer()
    api = ApiClient("http://test", transport=httpx.MockTransport(server))
    api.role, api.email = role, f"{role.lower()}@example.com"
    return CloudexShell(api), server


def type_in(monkeypatch: pytest.MonkeyPatch, answers: list[str]) -> list[str]:
    """Feed answers to input(); returns the questions that were asked."""
    asked: list[str] = []
    replies = iter(answers)
    monkeypatch.setattr("builtins.input", lambda question: asked.append(question) or next(replies))
    return asked


def get_posted_orders(server: FakeServer) -> list[dict]:
    return [body for method, path, body in server.sent if method == "POST" and path == "/api/orders"]


# --- placing ---


def test_place_combines_repeats_asks_for_mode_and_confirms(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("CUSTOMER")
    asked = type_in(monkeypatch, ["1", "2", "1", "", "", "offline", "y", "n"])

    shell.onecmd("order place")

    [body] = get_posted_orders(server)
    assert body["payment_mode"] == "OFFLINE"
    assert body["items"] == [{"product_id": "both", "quantity": 3}]  # 2 + 1 (Enter means 1)
    assert "  Payment, online/offline: " in asked
    assert "Placed ORD/000007" in capsys.readouterr().out


def test_only_common_mode_is_chosen_automatically(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("CUSTOMER")
    asked = type_in(monkeypatch, ["1", "", "2", "", "", "y", "n"])

    shell.onecmd("order place")

    assert get_posted_orders(server)[0]["payment_mode"] == "ONLINE"
    assert "  Payment, online/offline: " not in asked
    assert "online (the only option for these products)" in capsys.readouterr().out


def test_no_common_mode_stops_before_sending(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("CUSTOMER")
    type_in(monkeypatch, ["2", "", "3", "", ""])

    shell.onecmd("order place")

    assert get_posted_orders(server) == []
    assert "no payment mode in common" in capsys.readouterr().out


def test_answering_no_orders_nothing(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("CUSTOMER")
    type_in(monkeypatch, ["1", "", "", "online", "n"])

    shell.onecmd("order place")

    assert get_posted_orders(server) == []
    assert "Nothing was ordered." in capsys.readouterr().out


def test_bad_answers_are_asked_again(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("CUSTOMER")
    type_in(monkeypatch, ["9", "abc", "1", "0", "101", "5", "", "cash", "online", "y", "n"])

    shell.onecmd("order place")

    output = capsys.readouterr().out
    assert "Choose a product between 1 and 3." in output
    assert "Enter a whole number from 1 to 100." in output
    assert "Type online or offline." in output
    assert get_posted_orders(server)[0]["items"] == [{"product_id": "both", "quantity": 5}]


def test_repeated_product_cannot_pass_the_limit(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("CUSTOMER")
    # 60, then 100 more is refused and asked again; 40 more reaches exactly 100.
    type_in(monkeypatch, ["1", "60", "1", "100", "41", "40", "", "online", "y", "n"])

    shell.onecmd("order place")

    output = capsys.readouterr().out
    assert output.count("Enter a whole number from 1 to 40. You already have 60 in this order.") == 2
    assert get_posted_orders(server)[0]["items"] == [{"product_id": "both", "quantity": 100}]


def test_product_already_at_the_limit_asks_for_no_quantity(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("CUSTOMER")
    # The second "1" is refused at once; another product can still be added.
    asked = type_in(monkeypatch, ["1", "100", "1", "2", "100", "", "y", "n"])

    shell.onecmd("order place")

    assert "You already have 100 of Cloud Backup, the most one order allows." in capsys.readouterr().out
    assert asked.count("  Quantity [1]: ") == 2
    assert get_posted_orders(server)[0]["items"] == [
        {"product_id": "both", "quantity": 100},
        {"product_id": "online", "quantity": 100},
    ]


def test_dropped_connection_retries_once_with_the_same_order_key(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("CUSTOMER", FakeServer(fail_first_post=True))
    type_in(monkeypatch, ["1", "", "", "online", "y", "n"])

    shell.onecmd("order place")

    first_request, second_request = get_posted_orders(server)
    assert first_request["client_order_id"] == second_request["client_order_id"]
    output = capsys.readouterr().out
    assert "Trying once more with the same order key" in output and "Placed" in output


def test_summary_shows_lines_and_total(monkeypatch, capsys) -> None:
    shell, _ = build_shell_as("CUSTOMER")
    type_in(monkeypatch, ["1", "2", "2", "", "", "y", "n"])

    shell.onecmd("order place")

    output = capsys.readouterr().out
    assert "Order summary (payment: online)" in output
    assert "Rs 9,998.00" in output and "Rs 11,197.00" in output  # 2 x 4,999 and the total


# --- listing and showing ---


def test_customer_list_has_no_customer_column_and_uses_plain_words(capsys) -> None:
    shell, _ = build_shell_as("CUSTOMER")

    shell.onecmd("orders")

    output = capsys.readouterr().out
    header = output.splitlines()[1]
    assert "Customer" not in header and "Partner" not in header
    assert "waiting for approval" in output and "PENDING_APPROVAL" not in output
    assert format_time(ORDER["created_at"]) == "26 Dec 2026, 14:05" and "26 Dec 2026, 14:05" in output


def test_admin_list_has_customer_and_partner_columns(capsys) -> None:
    shell, _ = build_shell_as("ADMIN")

    shell.onecmd("orders")

    lines = capsys.readouterr().out.splitlines()
    assert "Customer" in lines[1] and "Partner" in lines[1]
    assert " - " in lines[3]  # no partner: centered hyphen


def test_partner_list_has_customer_but_no_partner_column(capsys) -> None:
    shell, _ = build_shell_as("PARTNER")

    shell.onecmd("orders")

    header = capsys.readouterr().out.splitlines()[1]
    assert "Customer" in header and "Partner" not in header


def test_status_and_page_options_are_sent(capsys) -> None:
    shell, server = build_shell_as("ADMIN")

    shell.onecmd("order list --status pending_approval --page 3")

    method, path, params = server.sent[-1]
    assert params == {"status": "PENDING_APPROVAL", "limit": "50", "offset": "100"}


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("order list --status shipped", "Unknown status 'shipped'"),
        ("order list --page 0", "Page must be a number from 1"),
        ("order list --colour red", "Unknown option '--colour'"),
    ],
)
def test_bad_list_options_explain_themselves(line: str, message: str, capsys) -> None:
    shell, server = build_shell_as("ADMIN")

    shell.onecmd(line)

    assert message in capsys.readouterr().out
    assert server.sent == []


def test_plural_with_status_points_to_the_official_form(capsys) -> None:
    shell, server = build_shell_as("ADMIN")

    shell.onecmd("orders --status paid")

    assert "Did you mean: order list --status paid" in capsys.readouterr().out
    assert server.sent == []


def test_show_uses_the_row_number(capsys) -> None:
    shell, server = build_shell_as("ADMIN")

    shell.onecmd("orders")
    shell.onecmd("order show 1")

    assert server.sent[-1][:2] == ("GET", "/api/orders/o1")
    output = capsys.readouterr().out
    assert "ORD/000007" in output and "Cloud Backup" in output and "Total" in output


# --- cancelling ---


def test_cancel_asks_first(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("CUSTOMER")
    asked = type_in(monkeypatch, ["y"])

    shell.onecmd("orders")
    shell.onecmd("order cancel 1")

    assert asked == ["Cancel ORD/000007 (Rs 4,999.00)? (y/n): "]
    assert server.sent[-1][:2] == ("POST", "/api/orders/o1/cancel")
    assert "Cancelled ORD/000007" in capsys.readouterr().out


def test_cancel_answered_no_changes_nothing(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("CUSTOMER")
    type_in(monkeypatch, ["n"])

    shell.onecmd("orders")
    shell.onecmd("order cancel 1")

    assert all(path != "/api/orders/o1/cancel" for _, path, _ in server.sent)
    assert "Nothing was changed." in capsys.readouterr().out


# --- help ---


def test_help_shows_place_and_cancel_only_to_customers(capsys) -> None:
    customer, _ = build_shell_as("CUSTOMER")
    admin, _ = build_shell_as("ADMIN")

    customer.onecmd("help")
    customer_output = capsys.readouterr().out
    admin.onecmd("help")
    admin_output = capsys.readouterr().out

    assert "list, place, show, pay, cancel" in customer_output
    orders_line = next(line for line in admin_output.splitlines() if "orders" in line)
    assert orders_line.split("orders", 1)[1].strip(" │|") == "list, show, approve, reject"
