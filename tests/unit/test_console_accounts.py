"""Console commands for partners and customers, against a fake API."""

import json

import httpx2 as httpx
import pytest

from console.api import ApiClient
from console.shell import CloudexShell

PARTNERS = [
    {
        "id": "p-north", "full_name": "North Resellers", "email": "north@example.com",
        "commission_bps": 1000, "customer_count": 1, "address": "5 Residency Road, Bengaluru",
    },
    {
        "id": "p-south", "full_name": "South Resellers", "email": "south@example.com",
        "commission_bps": 725, "customer_count": 0, "address": "22 Marine Drive, Kochi",
    },
]
CUSTOMERS = [
    {
        "id": "c-1", "full_name": "Dev Direct", "email": "direct@example.com",
        "billing_address": "9 Park Street, Kolkata", "partner_id": None, "partner_name": None,
    },
    {
        "id": "c-2", "full_name": "Ravi Kumar", "email": "ravi@example.com",
        "billing_address": "Flat 402, Sunrise Apartments, 12th Cross, MG Road, Bengaluru",
        "partner_id": "p-north", "partner_name": "North Resellers",
    },
]


class FakeServer:
    """Answers like the API and remembers what the console sent."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, dict | None]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.sent.append((request.method, request.url.path, body))
        path = request.url.path
        if request.method == "GET":
            return httpx.Response(200, json=PARTNERS if path == "/api/partners" else CUSTOMERS)
        if path == "/api/partners":
            return httpx.Response(201, json=PARTNERS[0] | body | {"id": "p-new"})
        if path.endswith("/commission"):
            return httpx.Response(200, json=PARTNERS[1] | body)
        owner = next((partner["full_name"] for partner in PARTNERS if partner["id"] == body.get("partner_id")), None)
        return httpx.Response(201, json=CUSTOMERS[0] | body | {"partner_name": owner})


def build_shell_as(role: str) -> tuple[CloudexShell, FakeServer]:
    server = FakeServer()
    api = ApiClient("http://test", transport=httpx.MockTransport(server))
    api.role, api.email = role, f"{role.lower()}@example.com"
    return CloudexShell(api), server


def type_answers(monkeypatch: pytest.MonkeyPatch, typed: list[str], passwords: list[str]) -> None:
    next_answers, next_passwords = iter(typed), iter(passwords)
    monkeypatch.setattr("builtins.input", lambda _: next(next_answers))
    monkeypatch.setattr("console.shell.getpass.getpass", lambda _: next(next_passwords))


# --- partners ---


def test_partner_list_shows_percent_and_customer_count(capsys: pytest.CaptureFixture[str]) -> None:
    shell, _ = build_shell_as("ADMIN")

    shell.onecmd("partners")

    output = capsys.readouterr().out
    assert "10.00%" in output and "7.25%" in output
    assert "p-north" not in output  # row numbers, never IDs


def test_partner_add_sends_basis_points(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("ADMIN")
    type_answers(monkeypatch, ["East Resellers", "east@example.com", "1 Hill Road", "8.5"], ["Secret123", "Secret123"])

    shell.onecmd("partner add")

    method, path, body = server.sent[-1]
    assert (method, path) == ("POST", "/api/partners")
    assert body == {
        "full_name": "East Resellers", "email": "east@example.com", "password": "Secret123",
        "address": "1 Hill Road", "commission_bps": 850,
    }
    assert "Created: East Resellers" in capsys.readouterr().out


def test_mismatched_passwords_create_nothing(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("ADMIN")
    type_answers(monkeypatch, ["East", "east@example.com"], ["Secret123", "Secret124"])

    shell.onecmd("partner add")

    assert server.sent == []
    assert "do not match" in capsys.readouterr().out


def test_partner_rate_shows_current_value_and_sends_only_a_change(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("ADMIN")
    asked: list[str] = []
    replies = iter(["6"])
    monkeypatch.setattr("builtins.input", lambda question: asked.append(question) or next(replies))

    shell.onecmd("partners")
    shell.onecmd("partner rate 2")

    assert asked == ["  Commission % [7.25]: "]
    assert server.sent[-1] == ("PATCH", "/api/partners/p-south/commission", {"commission_bps": 600})
    assert "7.25% -> 6.00%. New invoices use the new rate." in capsys.readouterr().out


def test_partner_rate_with_enter_changes_nothing(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("ADMIN")
    monkeypatch.setattr("builtins.input", lambda _: "")

    shell.onecmd("partners")
    shell.onecmd("partner rate 1")

    assert all(method == "GET" for method, _, _ in server.sent)
    assert "No changes made." in capsys.readouterr().out


# --- customers ---


def test_admin_customer_list_shows_partner_or_centered_hyphen(capsys) -> None:
    shell, _ = build_shell_as("ADMIN")

    shell.onecmd("customers")

    lines = capsys.readouterr().out.splitlines()
    direct = next(line for line in lines if "Dev Direct" in line)
    assert "Partner" in lines[1]
    assert " - " in direct and "Direct " not in direct.replace("Dev Direct", "")


def test_long_address_wraps_instead_of_being_cut(capsys) -> None:
    shell, _ = build_shell_as("ADMIN")

    shell.onecmd("customers")

    output = capsys.readouterr().out
    for word in ["Flat", "Sunrise", "Apartments,", "Cross,", "Bengaluru"]:
        assert word in output
    assert "..." not in output and "…" not in output


def test_partner_customer_list_has_no_partner_column(capsys) -> None:
    shell, _ = build_shell_as("PARTNER")

    shell.onecmd("customers")

    header = capsys.readouterr().out.splitlines()[1]
    assert "Partner" not in header and "Address" in header


def test_admin_adds_customer_with_a_partner(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("ADMIN")
    asked: list[str] = []
    replies = iter(["Asha Rao", "asha@example.com", "7 Lake View, Pune", "1"])
    monkeypatch.setattr("builtins.input", lambda question: asked.append(question) or next(replies))
    monkeypatch.setattr("console.shell.getpass.getpass", lambda _: "Secret123")

    shell.onecmd("customer add")

    assert asked[-1] == "  Enter partner number, or press Enter for no partner: "
    assert server.sent[-1][2]["partner_id"] == "p-north"
    assert "partner: North Resellers" in capsys.readouterr().out


def test_admin_presses_enter_for_no_partner(monkeypatch, capsys) -> None:
    shell, server = build_shell_as("ADMIN")
    type_answers(monkeypatch, ["Asha Rao", "asha@example.com", "7 Lake View", ""], ["Secret123", "Secret123"])

    shell.onecmd("customer add")

    assert "partner_id" not in server.sent[-1][2]
    assert "no partner" in capsys.readouterr().out


def test_partner_is_never_asked_to_choose_a_partner(monkeypatch) -> None:
    shell, server = build_shell_as("PARTNER")
    type_answers(monkeypatch, ["Asha Rao", "asha@example.com", "7 Lake View"], ["Secret123", "Secret123"])

    shell.onecmd("customer add")

    assert [path for _, path, _ in server.sent] == ["/api/customers"]
    assert "partner_id" not in server.sent[-1][2]


# --- help ---


def test_help_shows_new_groups_by_role(capsys) -> None:
    admin, _ = build_shell_as("ADMIN")
    partner, _ = build_shell_as("PARTNER")
    customer, _ = build_shell_as("CUSTOMER")

    admin.onecmd("help")
    admin_output = capsys.readouterr().out
    partner.onecmd("help")
    partner_output = capsys.readouterr().out
    customer.onecmd("help")
    customer_output = capsys.readouterr().out

    assert "list, add, rate" in admin_output and "customers" in admin_output
    assert "partners" not in partner_output and "customers" in partner_output
    assert "partners" not in customer_output and "customers" not in customer_output
