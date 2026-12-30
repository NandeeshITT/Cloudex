"""The same command rules for every group: products, partners, customers."""

import json

import httpx2 as httpx
import pytest

from console.api import ApiClient
from console.shell import CloudexShell

GROUPS = ["product", "partner", "customer"]


def build_admin_shell() -> tuple[CloudexShell, list[tuple[str, str]]]:
    calls: list[tuple[str, str]] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json=[])

    api = ApiClient("http://test", transport=httpx.MockTransport(handle_request))
    api.role, api.email = "ADMIN", "admin@example.com"
    return CloudexShell(api), calls


@pytest.mark.parametrize("line", ["Product List", "PARTNER LIST", "Customer list", "PRODUCTS"])
def test_command_words_ignore_capitals(line: str, capsys) -> None:
    shell, calls = build_admin_shell()

    shell.onecmd(line)

    assert calls and calls[-1][0] == "GET"
    assert "Unknown" not in capsys.readouterr().out


@pytest.mark.parametrize("group", GROUPS)
def test_plural_on_its_own_lists(group: str) -> None:
    shell, calls = build_admin_shell()

    shell.onecmd(f"{group}s")

    assert calls == [("GET", f"/api/{group}s")]


@pytest.mark.parametrize("group", GROUPS)
def test_plural_with_an_action_suggests_the_official_form_and_runs_nothing(group: str, capsys) -> None:
    shell, calls = build_admin_shell()

    shell.onecmd(f"{group}s add")

    assert calls == []
    assert f"Did you mean: {group} add" in capsys.readouterr().out


def test_plural_with_an_option_suggests_list(capsys) -> None:
    shell, calls = build_admin_shell()

    shell.onecmd("products --all")

    assert calls == []
    assert "Did you mean: product list --all" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("line", "suggestion"),
    [("partner ad", "partner add"), ("product archve", "product archive"), ("customer lst", "customer list")],
)
def test_action_typo_gets_a_suggestion_and_runs_nothing(line: str, suggestion: str, capsys) -> None:
    shell, calls = build_admin_shell()

    shell.onecmd(line)

    output = capsys.readouterr().out
    assert "Unknown action" in output and f"Did you mean: {suggestion}" in output
    assert calls == []


@pytest.mark.parametrize("group", GROUPS)
def test_unknown_action_shows_the_group_commands(group: str, capsys) -> None:
    shell, calls = build_admin_shell()

    shell.onecmd(f"{group} delete")

    output = capsys.readouterr().out
    assert "Unknown action 'delete'." in output
    assert f"{group} add" in output  # the group's commands are listed
    assert "Did you mean" not in output  # "delete" is not close to any action
    assert calls == []


@pytest.mark.parametrize("group", GROUPS)
def test_group_on_its_own_shows_its_commands(group: str, capsys) -> None:
    shell, _ = build_admin_shell()

    shell.onecmd(group)

    assert f"{group} list" in capsys.readouterr().out


def test_command_typo_gets_a_suggestion(capsys) -> None:
    shell, _ = build_admin_shell()

    shell.onecmd("partnr add")

    assert "Unknown command 'partnr'. Did you mean: partner" in capsys.readouterr().out


def test_prompt_answers_keep_their_capitals(monkeypatch) -> None:
    sent: list[bytes] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        return httpx.Response(
            201, json={"id": "x", "name": "VPN Pro", "price_paise": 100, "payment_modes": ["ONLINE"]}
        )

    api = ApiClient("http://test", transport=httpx.MockTransport(handle_request))
    api.role, api.email = "ADMIN", "admin@example.com"
    answers = iter(["VPN Pro", "1", "online"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    CloudexShell(api).onecmd("PRODUCT ADD")

    assert json.loads(sent[0])["name"] == "VPN Pro"  # only command words are lowercased
