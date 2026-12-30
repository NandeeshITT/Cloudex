import json

import httpx2 as httpx
import pytest

from console.api import ApiClient, ApiError
from console.formatting import (
    ASCII,
    UNICODE,
    draw_box,
    format_rupees,
    parse_percent,
    parse_rupees,
    draw_table,
)
from console.shell import CloudexShell


@pytest.mark.parametrize(
    ("paise", "text"),
    [
        (0, "Rs 0.00"),
        (499_900, "Rs 4,999.00"),
        (1_250_050, "Rs 12,500.50"),
        (10_000_000, "Rs 1,00,000.00"),
        (1_000_000_000, "Rs 1,00,00,000.00"),
    ],
)
def test_format_rupees_uses_indian_grouping(paise: int, text: str) -> None:
    assert format_rupees(paise) == text


@pytest.mark.parametrize(
    ("text", "paise"), [("4999", 499_900), ("4,999.5", 499_950), (" 1.05 ", 105)]
)
def test_parse_rupees(text: str, paise: int) -> None:
    assert parse_rupees(text) == paise


@pytest.mark.parametrize("text", ["abc", "1.234", "", "NaN"])
def test_parse_rupees_rejects_bad_amounts(text: str) -> None:
    with pytest.raises(ValueError):
        parse_rupees(text)


def test_table_has_borders_and_aligns_columns() -> None:
    text = draw_table(
        ["#", "Price"], [["1", "Rs 5.00"], ["10", "Rs 12.00"]], frozenset({0, 1}), style=UNICODE
    )

    assert text.splitlines() == [
        "┌────┬──────────┐",
        "│  # │    Price │",
        "├────┼──────────┤",
        "│  1 │  Rs 5.00 │",
        "│ 10 │ Rs 12.00 │",
        "└────┴──────────┘",
    ]


def test_long_text_wraps_inside_its_cell() -> None:
    text = draw_table(
        ["#", "Address"],
        [["1", "Flat 402, Sunrise Apartments, MG Road"], ["2", "Short"]],
        max_width={1: 16},
        style=ASCII,
    )

    # The column is as wide as its longest wrapped line, never wider than the limit.
    assert text.splitlines() == [
        "+---+----------------+",
        "| # | Address        |",
        "+---+----------------+",
        "| 1 | Flat 402,      |",
        "|   | Sunrise        |",
        "|   | Apartments, MG |",
        "|   | Road           |",
        "| 2 | Short          |",
        "+---+----------------+",
    ]


def test_empty_value_is_a_centered_hyphen() -> None:
    row = draw_table(["Partner"], [["-"]], style=ASCII).splitlines()[3]

    assert row == "|    -    |"


@pytest.mark.parametrize(("text", "basis_points"), [("10", 1000), ("7.25", 725), ("8.5%", 850), ("0", 0)])
def test_parse_percent(text: str, basis_points: int) -> None:
    assert parse_percent(text) == basis_points


@pytest.mark.parametrize("text", ["abc", "7.255", "-1", "100.01"])
def test_parse_percent_rejects_bad_values(text: str) -> None:
    with pytest.raises(ValueError):
        parse_percent(text)


def test_box_puts_the_title_in_the_border() -> None:
    assert draw_box("Help", ["login    Log in"], ASCII).splitlines() == [
        "+- Help ----------+",
        "| login    Log in |",
        "+-----------------+",
    ]


def test_box_title_never_touches_the_corner() -> None:
    top_border = draw_box("Commands", ["exit"], ASCII).splitlines()[0]

    assert top_border == "+- Commands -+"


def build_fake_api(handler) -> ApiClient:
    return ApiClient("http://test", transport=httpx.MockTransport(handler))


def get_help_output(role: str | None, topic: str, capsys: pytest.CaptureFixture[str]) -> str:
    api = build_fake_api(lambda request: httpx.Response(200, json=[]))
    api.role, api.email = role, "user@example.com" if role else None
    CloudexShell(api).onecmd(f"help {topic}")
    return capsys.readouterr().out


def test_logged_out_help_shows_only_login_and_exit(capsys: pytest.CaptureFixture[str]) -> None:
    output = get_help_output(None, "", capsys)

    assert "login" in output and "exit" in output
    assert "product" not in output and "logout" not in output
    assert "Log in" not in output  # the command name is enough


def test_admin_help_lists_groups_in_one_line_each(capsys: pytest.CaptureFixture[str]) -> None:
    output = get_help_output("ADMIN", "", capsys)

    assert "list, add, edit, archive" in output
    assert "logout, exit" in output
    assert "help products" in output


def test_customer_sees_only_commands_they_can_use(capsys: pytest.CaptureFixture[str]) -> None:
    output = get_help_output("CUSTOMER", "products", capsys)

    assert "product list" in output
    assert "--all" not in output and "product add" not in output and "Tip" not in output


@pytest.mark.parametrize("role", [None, "ADMIN", "PARTNER", "CUSTOMER"])
@pytest.mark.parametrize("topic", ["", "products"])
def test_help_never_shows_placeholder_symbols(
    role: str | None, topic: str, capsys: pytest.CaptureFixture[str]
) -> None:
    output = get_help_output(role, topic, capsys)

    assert not any(symbol in output for symbol in "[]<>")


def test_wrong_product_command_shows_product_help(capsys: pytest.CaptureFixture[str]) -> None:
    api = build_fake_api(lambda request: httpx.Response(200, json=[]))
    api.role, api.email = "ADMIN", "admin@example.com"

    CloudexShell(api).onecmd("product delete")

    assert "product archive" in capsys.readouterr().out


def test_login_keeps_token_and_sends_it_afterwards() -> None:
    sent_tokens: list[str | None] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        sent_tokens.append(request.headers.get("Authorization"))
        if request.url.path == "/api/auth/login":
            return httpx.Response(200, json={"token": "abc", "role": "ADMIN"})
        return httpx.Response(200, json=[])

    api = build_fake_api(handle_request)
    api.login("admin@example.com", "pw")
    api.get("/api/products")

    assert api.role == "ADMIN"
    assert sent_tokens == [None, "Bearer abc"]


def test_api_error_shape_becomes_api_error() -> None:
    def handle_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"code": "FORBIDDEN", "message": "No"}})

    with pytest.raises(ApiError) as caught:
        build_fake_api(handle_request).get("/api/products")

    assert (caught.value.code, caught.value.message) == ("FORBIDDEN", "No")


def test_unreachable_server_gives_a_friendly_error() -> None:
    def handle_request(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(ApiError) as caught:
        build_fake_api(handle_request).get("/api/products")

    assert caught.value.code == "SERVER_UNREACHABLE"


def test_shell_prints_errors_instead_of_crashing(capsys: pytest.CaptureFixture[str]) -> None:
    def handle_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"code": "NOT_AUTHENTICATED", "message": "Please log in"}})

    shell = CloudexShell(build_fake_api(handle_request))
    shell.onecmd("products")

    assert "NOT_AUTHENTICATED" in capsys.readouterr().out


PRODUCTS = [
    {"id": "id-a", "name": "Alpha", "price_paise": 100, "payment_modes": ["ONLINE"], "is_archived": False},
    {"id": "id-b", "name": "Beta", "price_paise": 200, "payment_modes": ["OFFLINE"], "is_archived": False},
]


def build_catalog_api(calls: list[tuple[str, str]]) -> ApiClient:
    def handle_request(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json=PRODUCTS)
        return httpx.Response(200, json=PRODUCTS[1] | {"is_archived": True})

    return build_fake_api(handle_request)


def test_list_shows_row_numbers_not_ids(capsys: pytest.CaptureFixture[str]) -> None:
    CloudexShell(build_catalog_api([])).onecmd("products")

    lines = capsys.readouterr().out.splitlines()
    assert any(" 1 " in line and "Alpha" in line for line in lines)
    assert any(" 2 " in line and "Beta" in line for line in lines)
    assert not any("id-a" in line for line in lines)


def test_row_number_picks_the_product_from_the_last_list() -> None:
    calls: list[tuple[str, str]] = []
    shell = CloudexShell(build_catalog_api(calls))

    shell.onecmd("products")
    shell.onecmd("product archive 2")

    assert calls[-1] == ("POST", "/api/products/id-b/archive")


def test_no_row_number_shows_the_list_and_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr("builtins.input", lambda _: "2")

    CloudexShell(build_catalog_api(calls)).onecmd("product archive")

    assert calls == [("GET", "/api/products"), ("POST", "/api/products/id-b/archive")]


@pytest.mark.parametrize(
    ("commands", "message"),
    [
        (["product archive 1"], "Run 'products' first"),
        (["products", "product archive 3"], "between 1 and 2"),
        (["products", "product archive abc"], "row number"),
    ],
    ids=["no list yet", "row out of range", "not a number"],
)
def test_bad_row_number_explains_what_to_do(
    commands: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[str, str]] = []
    shell = CloudexShell(build_catalog_api(calls))

    for command in commands:
        shell.onecmd(command)

    assert message in capsys.readouterr().out
    assert ("POST", "/api/products/id-a/archive") not in calls


def test_unarchive_offers_only_archived_products(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    archived = [PRODUCTS[1] | {"is_archived": True}]
    calls: list[tuple[str, str]] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "GET":
            # The server does the filtering, so the console must ask for it.
            assert request.url.params["archived_only"] == "true"
            return httpx.Response(200, json=archived)
        return httpx.Response(200, json=PRODUCTS[1])

    monkeypatch.setattr("builtins.input", lambda _: "1")
    CloudexShell(build_fake_api(handle_request)).onecmd("product unarchive")

    output = capsys.readouterr().out
    assert "Beta" in output
    assert calls[-1] == ("POST", "/api/products/id-b/unarchive")
    assert "Unarchived: Beta" in output


def test_unarchive_of_an_active_row_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[tuple[str, str]] = []
    shell = CloudexShell(build_catalog_api(calls))

    shell.onecmd("products")
    shell.onecmd("product unarchive 1")

    assert "Alpha is already active." in capsys.readouterr().out
    assert all(method == "GET" for method, _ in calls)


def test_name_clash_error_is_shown_in_full(capsys: pytest.CaptureFixture[str]) -> None:
    message = "Cannot unarchive 'Beta': an active product already has this name."

    def handle_request(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=[PRODUCTS[1] | {"is_archived": True}])
        return httpx.Response(409, json={"error": {"code": "PRODUCT_NAME_TAKEN", "message": message}})

    shell = CloudexShell(build_fake_api(handle_request))
    shell.onecmd("product list --all")
    shell.onecmd("product unarchive 1")

    assert f"Error [PRODUCT_NAME_TAKEN]: {message}" in capsys.readouterr().out


def edit_with_answers(
    monkeypatch: pytest.MonkeyPatch, answers: list[str]
) -> tuple[list[dict], list[str]]:
    """Run 'product edit 2' and return (bodies sent, questions asked)."""
    sent: list[dict] = []
    asked: list[str] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=PRODUCTS)
        sent.append(json.loads(request.content))
        return httpx.Response(200, json=PRODUCTS[1])

    replies = iter(answers)

    def answer_question(question: str) -> str:
        asked.append(question)
        return next(replies)

    monkeypatch.setattr("builtins.input", answer_question)
    shell = CloudexShell(build_fake_api(handle_request))
    shell.onecmd("products")
    shell.onecmd("product edit 2")
    return sent, asked


def test_edit_shows_current_values_and_sends_only_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent, asked = edit_with_answers(monkeypatch, ["", "3.50", ""])

    assert asked == [
        "  Name [Beta]: ",
        "  Price in rupees [2.00]: ",
        "  Payment, online/offline/both [offline]: ",
    ]
    assert sent == [{"price_paise": 350}]


def test_edit_with_nothing_changed_sends_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent, _ = edit_with_answers(monkeypatch, ["", "2", "offline"])

    assert sent == []
    assert "No changes made." in capsys.readouterr().out


def test_product_add_sends_paise_and_modes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent: list[dict] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent.append(body)
        return httpx.Response(201, json={"id": "p1", "is_archived": False, **body})

    answers = iter(["VPN", "2999.50", "both"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    CloudexShell(build_fake_api(handle_request)).onecmd("product add")

    assert sent == [{"name": "VPN", "price_paise": 299_950, "payment_modes": ["ONLINE", "OFFLINE"]}]
    assert "Created: VPN  Rs 2,999.50  online/offline" in capsys.readouterr().out
