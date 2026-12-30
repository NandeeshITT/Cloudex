"""The console never throws the user out: whatever goes wrong, they stay at the prompt."""

import httpx2 as httpx
import pytest

from console.api import ApiClient
from console.shell import CloudexShell


def build_logged_in_shell(handler) -> CloudexShell:
    api = ApiClient("http://test", transport=httpx.MockTransport(handler))
    api.role, api.email, api.token = "ADMIN", "admin@example.com", "token"
    return CloudexShell(api)


def return_empty_list(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=[])


@pytest.mark.parametrize("interruption", [EOFError, KeyboardInterrupt], ids=["Ctrl+Z", "Ctrl+C"])
def test_interrupting_a_question_cancels_only_that_command(interruption, monkeypatch, capsys) -> None:
    shell = build_logged_in_shell(return_empty_list)

    def interrupt(prompt: str = "") -> str:
        raise interruption

    monkeypatch.setattr("builtins.input", interrupt)

    stop = shell.onecmd("product add")

    assert stop is False  # the console keeps running
    assert "Cancelled." in capsys.readouterr().out
    assert shell.api.role == "ADMIN"  # still logged in


def test_unexpected_reply_does_not_crash_the_console(capsys) -> None:
    shell = build_logged_in_shell(lambda request: httpx.Response(200, json=[{"id": "x"}]))  # missing fields

    stop = shell.onecmd("products")

    assert stop is False
    assert "Something went wrong in the console (KeyError). Please try again." in capsys.readouterr().out


def test_expired_session_logs_out_and_says_so(capsys) -> None:
    expired_response = httpx.Response(401, json={"error": {"code": "NOT_AUTHENTICATED", "message": "Please log in again"}})
    shell = build_logged_in_shell(lambda request: expired_response)
    shell._last_products = [{"id": "p"}]

    shell.onecmd("products")
    shell.postcmd(False, "products")

    assert "Your session has expired. Please log in again." in capsys.readouterr().out
    assert shell.api.role is None and shell.api.token is None
    assert shell.prompt == "cloudex> "
    assert shell._last_products == []  # rows from the old session can't be used


def test_not_logged_in_still_gets_the_normal_message(capsys) -> None:
    not_logged_in_response = httpx.Response(401, json={"error": {"code": "NOT_AUTHENTICATED", "message": "Please log in"}})
    api = ApiClient("http://test", transport=httpx.MockTransport(lambda request: not_logged_in_response))
    shell = CloudexShell(api)

    shell.onecmd("products")

    output = capsys.readouterr().out
    assert "Error [NOT_AUTHENTICATED]: Please log in" in output
    assert "expired" not in output


def test_server_error_is_shown_and_the_console_carries_on(capsys) -> None:
    failing_response = httpx.Response(500, json={"error": {"code": "INTERNAL_ERROR", "message": "Something went wrong"}})
    shell = build_logged_in_shell(lambda request: failing_response)

    assert shell.onecmd("products") is False
    assert "Error [INTERNAL_ERROR]: Something went wrong" in capsys.readouterr().out
