"""Console: admin approval and rejection of offline orders."""

import json

import httpx2 as httpx
import pytest

from console.api import ApiClient
from console.shell import CloudexShell

WAITING = {
    "id": "o4", "number": "ORD/000004", "status": "PENDING_APPROVAL", "payment_mode": "OFFLINE",
    "total_paise": 1_250_000, "customer_name": "Meera Nair", "partner_name": "South Resellers",
    "created_at": "2026-12-26T08:35:00Z", "updated_at": "2026-12-26T08:35:00Z",
    "payment_reference": None, "items": [],
}


class FakeServer:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, object]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        params = dict(request.url.params)
        self.sent.append((request.method, request.url.path, body if request.method == "POST" else params))
        if request.url.path.endswith("/approve"):
            return httpx.Response(200, json=WAITING | {"status": "PAID", "invoice_number": "INV/2627/000002"})
        if request.url.path.endswith("/reject"):
            return httpx.Response(200, json=WAITING | {"status": "REJECTED"})
        return httpx.Response(200, json=[WAITING])


def build_admin_shell(server: FakeServer) -> CloudexShell:
    api = ApiClient("http://test", transport=httpx.MockTransport(server))
    api.role, api.email = "ADMIN", "admin@example.com"
    return CloudexShell(api)


def type_in(monkeypatch, answers: list[str]) -> list[str]:
    asked: list[str] = []
    replies = iter(answers)
    monkeypatch.setattr("builtins.input", lambda question: asked.append(question) or next(replies))
    return asked


def get_posts(server: FakeServer) -> list[tuple[str, object]]:
    return [(path, body) for method, path, body in server.sent if method == "POST"]


def test_approve_lists_only_orders_waiting_for_approval(monkeypatch, capsys) -> None:
    server = FakeServer()
    asked = type_in(monkeypatch, ["1", "y"])

    build_admin_shell(server).onecmd("order approve")

    assert server.sent[0][2]["status"] == "PENDING_APPROVAL"
    assert asked[-1] == "Approve ORD/000004 (Rs 12,500.00) as paid? (y/n): "
    assert get_posts(server) == [("/api/orders/o4/approve", None)]
    assert "Approved ORD/000004. Invoice INV/2627/000002 created." in capsys.readouterr().out


def test_reject_with_a_reason(monkeypatch, capsys) -> None:
    server = FakeServer()
    type_in(monkeypatch, ["1", "Bank transfer not received", "y"])

    build_admin_shell(server).onecmd("order reject")

    assert get_posts(server) == [("/api/orders/o4/reject", {"reason": "Bank transfer not received"})]
    assert "Rejected ORD/000004." in capsys.readouterr().out


def test_reject_without_a_reason_sends_no_body(monkeypatch) -> None:
    server = FakeServer()
    type_in(monkeypatch, ["1", "", "y"])

    build_admin_shell(server).onecmd("order reject")

    assert get_posts(server) == [("/api/orders/o4/reject", None)]


@pytest.mark.parametrize("command", ["order approve 1", "order reject 1"])
def test_answering_no_changes_nothing(command: str, monkeypatch, capsys) -> None:
    server = FakeServer()
    shell = build_admin_shell(server)
    shell._last_orders = [WAITING]
    type_in(monkeypatch, ["", "n"] if "reject" in command else ["n"])

    shell.onecmd(command)

    assert get_posts(server) == []
    assert "Nothing was changed." in capsys.readouterr().out


@pytest.mark.parametrize("command", ["order approve 1", "order reject 1"])
def test_row_not_waiting_for_approval_is_caught_locally(command: str, capsys) -> None:
    server = FakeServer()
    shell = build_admin_shell(server)
    shell._last_orders = [WAITING | {"status": "PENDING_PAYMENT", "number": "ORD/000009"}]

    shell.onecmd(command)

    assert "ORD/000009 is not waiting for approval." in capsys.readouterr().out
    assert get_posts(server) == []


def test_help_shows_approve_and_reject_only_to_admins(capsys) -> None:
    build_admin_shell(FakeServer()).onecmd("help orders")
    admin_output = capsys.readouterr().out
    api = ApiClient("http://test", transport=httpx.MockTransport(FakeServer()))
    api.role, api.email = "CUSTOMER", "c@example.com"
    CloudexShell(api).onecmd("help orders")
    customer_output = capsys.readouterr().out

    assert "order approve" in admin_output and "order reject" in admin_output
    assert "order approve" not in customer_output and "order reject" not in customer_output
