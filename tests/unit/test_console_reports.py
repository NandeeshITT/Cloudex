"""Console reports: the pages and the commands."""

import httpx2 as httpx
import pytest

from console.api import ApiClient
from console.formatting import ASCII, build_month_heading
from console.report_pages import build_commission_page, build_revenue_page, build_spend_page
from console.shell import CloudexShell

REVENUE = {
    "month": "2026-12", "invoice_count": 3, "total_paise": 180_000, "commission_paise": 15_000,
    "net_paise": 165_000, "direct": {"invoice_count": 1, "total_paise": 30_000},
    "partners": [{"partner_id": "p1", "partner_name": "North Resellers", "invoice_count": 2,
                  "total_paise": 150_000, "commission_paise": 15_000, "net_paise": 135_000}],
}
EMPTY_REVENUE = REVENUE | {"invoice_count": 0, "total_paise": 0, "commission_paise": 0, "net_paise": 0,
                           "direct": {"invoice_count": 0, "total_paise": 0}, "partners": []}
COMMISSION = {
    "month": "2026-12", "partner_id": "p1", "partner_name": "North Resellers",
    "month_total_paise": 49_990, "all_time_total_paise": 124_975,
    "entries": [{"invoice_number": "INV/2627/000001", "issued_at": "2026-12-26T08:40:00Z",
                 "invoice_total_paise": 499_900, "commission_bps": 1000, "amount_paise": 49_990}],
}
SPEND = {
    "invoice_count": 2, "total_spent_paise": 1_119_700,
    "products": [{"product_id": "a", "product_name": "Cloud Backup", "quantity": 2, "total_paise": 999_800}],
}
PARTNERS = [{"id": "p1", "full_name": "North Resellers", "email": "n@example.com", "commission_bps": 1000,
             "customer_count": 1, "address": "1 Road"}]


# --- the pages ---


def test_month_heading_knows_the_length_of_each_month() -> None:
    assert build_month_heading("2026-12") == ("DECEMBER 2026", "1 Dec 2026 to 31 Dec 2026, Indian time")
    assert build_month_heading("2027-02") == ("FEBRUARY 2027", "1 Feb 2027 to 28 Feb 2027, Indian time")
    assert build_month_heading("2028-02")[1] == "1 Feb 2028 to 29 Feb 2028, Indian time"  # leap year


@pytest.mark.parametrize("page", [build_revenue_page(REVENUE, ASCII), build_commission_page(COMMISSION, ASCII),
                                  build_spend_page(SPEND, ASCII), build_revenue_page(EMPTY_REVENUE, ASCII)])
def test_every_page_is_a_fixed_width_frame(page: str) -> None:
    assert all(len(line) == 70 for line in page.splitlines())


def test_revenue_page_shows_totals_and_each_seller() -> None:
    page = build_revenue_page(REVENUE, ASCII)

    assert "REVENUE  DECEMBER 2026" in page
    for text in ["Rs 1,800.00", "Rs 150.00", "Rs 1,650.00", "North Resellers", "Rs 1,350.00", "Total"]:
        assert text in page, text
    direct = next(line for line in page.splitlines() if "Direct" in line)
    assert " - " in direct  # no commission on direct sales


def test_empty_month_still_shows_the_page() -> None:
    page = build_revenue_page(EMPTY_REVENUE, ASCII)

    assert "Rs 0.00" in page and "No invoices in this month." in page
    assert "Sold by" not in page


def test_commission_page_shows_the_rate_used() -> None:
    page = build_commission_page(COMMISSION, ASCII)

    for text in ["COMMISSION  DECEMBER 2026", "North Resellers", "Rs 499.90", "Rs 1,249.75",
                 "INV/2627/000001", "26 Dec 2026", "10.00%"]:
        assert text in page, text


def test_spend_page_lists_products() -> None:
    page = build_spend_page(SPEND, ASCII)

    assert "YOUR SPENDING" in page and "Rs 11,197.00" in page and "Cloud Backup" in page


def test_nothing_bought_yet() -> None:
    assert "Nothing bought yet." in build_spend_page({"invoice_count": 0, "total_spent_paise": 0, "products": []}, ASCII)


def test_monthly_spend_page_names_the_month() -> None:
    empty_month = {"month": "2026-12", "invoice_count": 0, "total_spent_paise": 0, "products": []}

    page = build_spend_page(empty_month, ASCII)

    assert "YOUR SPENDING  DECEMBER 2026" in page
    assert "1 Dec 2026 to 31 Dec 2026, Indian time" in page
    assert "Nothing bought in this month." in page
    assert all(len(line) == 70 for line in page.splitlines())


def test_long_partner_name_wraps_inside_its_column() -> None:
    long_name = "North Eastern Cloud Resellers and Managed Services Private Limited"
    report = REVENUE | {"partners": [REVENUE["partners"][0] | {"partner_name": long_name}]}

    page = build_revenue_page(report, ASCII).splitlines()

    assert all(len(line) == 70 for line in page)
    assert "Limited" in "\n".join(page)


# --- the commands ---


class FakeServer:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.sent.append((request.url.path, dict(request.url.params)))
        answers = {
            "/api/reports/revenue": REVENUE,
            "/api/reports/commission": COMMISSION,
            "/api/reports/spend": SPEND | {"month": request.url.params.get("month")},
            "/api/partners": PARTNERS,
        }
        return httpx.Response(200, json=answers[request.url.path])


def build_shell_as(role: str) -> tuple[CloudexShell, FakeServer]:
    server = FakeServer()
    api = ApiClient("http://test", transport=httpx.MockTransport(server))
    api.role, api.email = role, f"{role.lower()}@example.com"
    return CloudexShell(api), server


def test_revenue_for_a_given_month(capsys) -> None:
    shell, server = build_shell_as("ADMIN")

    shell.onecmd("report revenue 2026-12")

    assert server.sent == [("/api/reports/revenue", {"month": "2026-12"})]
    assert "REVENUE  DECEMBER 2026" in capsys.readouterr().out


def test_month_left_out_means_this_month(monkeypatch) -> None:
    monkeypatch.setattr("console.shell.get_current_month", lambda: "2026-11")
    shell, server = build_shell_as("ADMIN")

    shell.onecmd("report revenue")

    assert server.sent[0][1]["month"] == "2026-11"


@pytest.mark.parametrize("line", ["report revenue 2026-13", "report revenue December", "report revenue 2026-12 extra"])
def test_bad_month_explains_itself(line: str, capsys) -> None:
    shell, server = build_shell_as("ADMIN")

    shell.onecmd(line)

    assert "Use a month like 2026-12." in capsys.readouterr().out
    assert server.sent == []


def test_partner_sees_own_commission_without_choosing(capsys) -> None:
    shell, server = build_shell_as("PARTNER")

    shell.onecmd("report commission 2026-12")

    assert server.sent == [("/api/reports/commission", {"month": "2026-12"})]
    assert "North Resellers" in capsys.readouterr().out


def test_admin_chooses_a_partner_for_commission(monkeypatch) -> None:
    shell, server = build_shell_as("ADMIN")
    monkeypatch.setattr("builtins.input", lambda _: "1")

    shell.onecmd("report commission 2026-12")

    assert server.sent[-1] == ("/api/reports/commission", {"month": "2026-12", "partner_id": "p1"})


def test_spend_without_a_month_is_all_time(capsys) -> None:
    shell, server = build_shell_as("CUSTOMER")

    shell.onecmd("report spend")

    assert server.sent == [("/api/reports/spend", {})]
    assert "YOUR SPENDING  ALL TIME" in capsys.readouterr().out


def test_spend_for_a_month(capsys) -> None:
    shell, server = build_shell_as("CUSTOMER")

    shell.onecmd("report spend 2026-11")

    assert server.sent == [("/api/reports/spend", {"month": "2026-11"})]
    output = capsys.readouterr().out
    assert "YOUR SPENDING  NOVEMBER 2026" in output
    assert "1 Nov 2026 to 30 Nov 2026, Indian time" in output


def test_spend_with_a_bad_month_explains_itself(capsys) -> None:
    shell, server = build_shell_as("CUSTOMER")

    shell.onecmd("report spend 2026-13")

    assert "Use a month like 2026-12." in capsys.readouterr().out
    assert server.sent == []


def test_reports_alone_shows_the_report_commands(capsys) -> None:
    shell, _ = build_shell_as("ADMIN")

    shell.onecmd("reports")

    assert "report revenue" in capsys.readouterr().out


def test_reports_with_an_action_points_to_report(capsys) -> None:
    shell, server = build_shell_as("ADMIN")

    shell.onecmd("reports revenue")

    assert "Did you mean: report revenue" in capsys.readouterr().out
    assert server.sent == []


@pytest.mark.parametrize(
    ("role", "visible", "hidden"),
    [
        ("ADMIN", ["report revenue", "report commission"], ["report spend"]),
        ("PARTNER", ["report commission"], ["report revenue", "report spend"]),
        ("CUSTOMER", ["report spend"], ["report revenue", "report commission"]),
    ],
)
def test_report_help_depends_on_the_role(role, visible, hidden, capsys) -> None:
    shell, _ = build_shell_as(role)

    shell.onecmd("help reports")

    output = capsys.readouterr().out
    assert all(command in output for command in visible)
    assert not any(command in output for command in hidden)
