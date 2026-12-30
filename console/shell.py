"""The interactive console. Type "help" for the commands."""

import cmd
import difflib
import getpass
import re
import shlex
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from console.api import ApiClient, ApiError
from console.invoice_page import build_invoice_page
from console.report_pages import build_commission_page, build_revenue_page, build_spend_page
from console.formatting import (
    EMPTY,
    draw_box,
    get_current_month,
    format_percent,
    format_rupees,
    format_time,
    parse_percent,
    parse_rupees,
    draw_table,
)

PAYMENT_MODES_BY_WORD = {"online": ["ONLINE"], "offline": ["OFFLINE"], "both": ["ONLINE", "OFFLINE"]}
ADDRESS_WIDTH = 30  # longer addresses wrap onto extra lines in tables
PAGE_SIZE = 50  # rows per page, in every list
MAX_QUANTITY = 100

# Order statuses in plain words for tables.
STATUS_WORDS = {
    "PENDING_PAYMENT": "waiting for payment",
    "PENDING_APPROVAL": "waiting for approval",
    "PAID": "paid",
    "FAILED": "payment failed",
    "REJECTED": "rejected",
    "CANCELLED": "cancelled",
}

# --- Help: grouped, and showing each user only the commands their role can use ---

EVERYONE = frozenset({"ADMIN", "PARTNER", "CUSTOMER"})
ADMIN = frozenset({"ADMIN"})
ADMIN_OR_PARTNER = frozenset({"ADMIN", "PARTNER"})
CUSTOMER = frozenset({"CUSTOMER"})


@dataclass(frozen=True)
class HelpLine:
    command: str
    description: str = ""  # left empty when the command name says it all
    roles: frozenset[str] = EVERYONE


@dataclass(frozen=True)
class HelpGroup:
    name: str
    title: str
    lines: tuple[HelpLine, ...]
    tip: str = ""
    tip_roles: frozenset[str] = EVERYONE

    def get_visible_lines(self, role: str) -> list[HelpLine]:
        return [line for line in self.lines if role in line.roles]

    def build_summary(self, role: str) -> str:
        """"product list", "product add", "logout" -> "list, add, logout"."""
        words = [line.command.split()[1:2] or [line.command] for line in self.get_visible_lines(role)]
        return ", ".join(dict.fromkeys(word for [word] in words))


HELP_GROUPS = (
    HelpGroup(
        "products",
        "Products",
        (
            HelpLine("product list", "Active products"),
            HelpLine("product list --all", "Include archived", ADMIN),
            HelpLine("product list --page 2", "More products"),
            HelpLine("product add", "Add a product", ADMIN),
            HelpLine("product edit", "Change a product", ADMIN),
            HelpLine("product archive", "Stop selling a product", ADMIN),
            HelpLine("product unarchive", "Sell an archived product again", ADMIN),
        ),
        tip="Add a row number to skip the list, e.g. product edit 2",
        tip_roles=ADMIN,
    ),
    HelpGroup(
        "partners",
        "Partners",
        (
            HelpLine("partner list", "All partners", ADMIN),
            HelpLine("partner list --page 2", "More partners", ADMIN),
            HelpLine("partner add", "Add a partner", ADMIN),
            HelpLine("partner rate", "Change a partner's commission", ADMIN),
        ),
        tip="Add a row number to skip the list, e.g. partner rate 2",
        tip_roles=ADMIN,
    ),
    HelpGroup(
        "customers",
        "Customers",
        (
            HelpLine("customer list", "Customers you can see", ADMIN_OR_PARTNER),
            HelpLine("customer list --page 2", "More customers", ADMIN_OR_PARTNER),
            HelpLine("customer add", "Add a customer", ADMIN_OR_PARTNER),
        ),
    ),
    HelpGroup(
        "orders",
        "Orders",
        (
            HelpLine("order list", "Orders you can see, newest first"),
            HelpLine("order list --status pending_approval", "Only orders with that status"),
            HelpLine("order list --page 2", "Older orders"),
            HelpLine("order place", "Place an order", CUSTOMER),
            HelpLine("order show", "Order details"),
            HelpLine("order pay", "Pay an online order (simulated gateway)", CUSTOMER),
            HelpLine("order cancel", "Cancel an unpaid order", CUSTOMER),
            HelpLine("order approve", "Offline payment received: mark paid", ADMIN),
            HelpLine("order reject", "Offline payment not received", ADMIN),
        ),
        tip="Add a row number to skip the list, e.g. order show 2",
    ),
    HelpGroup(
        "invoices",
        "Invoices",
        (
            HelpLine("invoice list", "Invoices you can see, newest first"),
            HelpLine("invoice list --page 2", "Older invoices"),
            HelpLine("invoice show", "The full invoice"),
        ),
        tip="Add a row number to skip the list, e.g. invoice show 2",
    ),
    HelpGroup(
        "reports",
        "Reports",
        (
            HelpLine("report revenue", "This month's revenue", ADMIN),
            HelpLine("report revenue 2026-12", "Revenue for another month", ADMIN),
            HelpLine("report commission", "Commission earned this month", ADMIN_OR_PARTNER),
            HelpLine("report commission 2026-12", "Commission for another month", ADMIN_OR_PARTNER),
            HelpLine("report spend", "What you have spent", CUSTOMER),
        ),
    ),
    HelpGroup(
        "account",
        "Account",
        (HelpLine("logout"), HelpLine("exit")),
    ),
)

LOGGED_OUT_HELP = [HelpLine("login"), HelpLine("exit")]


def _align_two_columns(pairs: list[tuple[str, str]]) -> list[str]:
    width = max(len(left) for left, _ in pairs)
    return [f"{left.ljust(width)}    {right}".rstrip() for left, right in pairs]


class CloudexShell(cmd.Cmd):
    def __init__(self, api: ApiClient) -> None:
        super().__init__()
        self.api = api
        # The last list of each kind, so users can say "row 2" instead of typing an ID.
        self._last_products: list[dict[str, Any]] = []
        self._last_partners: list[dict[str, Any]] = []
        self._last_orders: list[dict[str, Any]] = []
        self._last_invoices: list[dict[str, Any]] = []
        self.intro = draw_box("Cloudex", ["Billing and reseller console", "Type 'help' to begin"])
        self._update_prompt()

    # --- plumbing ---

    def onecmd(self, line: str) -> bool:
        """Run one command. Whatever goes wrong, report it and stay at the prompt."""
        try:
            return super().onecmd(line)
        except ApiError as error:
            if error.code == "NOT_AUTHENTICATED" and self.api.role is not None:
                # The login token ran out (60 minutes): forget it, so the prompt is honest.
                self._forget_login()
                print("Your session has expired. Please log in again.")
            else:
                print(f"Error [{error.code}]: {error.message}")
        except ValueError as error:
            print(f"Error: {error}")
        except (EOFError, KeyboardInterrupt):
            # Ctrl+Z or Ctrl+C while answering a question: stop this command only.
            print("\nCancelled.")
        except Exception as error:  # a safety net, so a bug never throws the user out
            print(f"Something went wrong in the console ({type(error).__name__}). Please try again.")
        return False

    def _forget_login(self) -> None:
        self.api.logout()
        self._last_products = []
        self._last_partners = []
        self._last_orders = []
        self._last_invoices = []

    def postcmd(self, stop: bool, line: str) -> bool:
        self._update_prompt()
        return stop

    def emptyline(self) -> bool:
        return False  # don't repeat the last command on Enter

    def parseline(self, line: str) -> tuple[str | None, str | None, str]:
        """Command words ignore capitals: "Partner add" works like "partner add"."""
        command, arg, line = super().parseline(line)
        return (command.lower() if command else command), arg, line

    def default(self, line: str) -> None:
        word = line.split()[0].lower()
        hint = _suggest_closest(word, self._get_command_names())
        print(f"Unknown command '{word}'.{hint or ' Type help to see the commands.'}")

    def _get_command_names(self) -> list[str]:
        return [name[3:] for name in self.get_names() if name.startswith("do_") and name != "do_EOF"]

    def _update_prompt(self) -> None:
        user_label = f" {self.api.email} ({self.api.role.lower()})" if self.api.role else ""
        self.prompt = f"cloudex{user_label}> "

    @property
    def _is_admin(self) -> bool:
        return self.api.role == "ADMIN"

    # --- help ---

    def do_help(self, arg: str) -> None:
        topic = arg.strip().lower()
        role = self.api.role
        if role is None:
            if topic:
                print("Log in first to see those commands.")
            print(draw_box("Commands", _align_two_columns(
                [(help_line.command, help_line.description) for help_line in LOGGED_OUT_HELP]
            )))
            return
        if not topic:
            groups = [help_group for help_group in HELP_GROUPS if help_group.get_visible_lines(role)]
            print(draw_box("Commands", _align_two_columns(
                [(help_group.name, help_group.build_summary(role)) for help_group in groups]
            )))
            print("Type 'help products' for details.")
            return
        group = next(
            (help_group for help_group in HELP_GROUPS if topic in (help_group.name, help_group.name.rstrip("s"))),
            None,
        )
        if group is None or not group.get_visible_lines(role):
            print(f"No help for '{topic}'. Type 'help' to see the topics.")
            return
        self._print_help_group(group)

    def _print_help_group(self, group: HelpGroup) -> None:
        role = self.api.role or ""
        lines = group.get_visible_lines(role)
        print(draw_box(group.title, _align_two_columns(
            [(help_line.command, help_line.description) for help_line in lines]
        )))
        if group.tip and role in group.tip_roles:
            print(f"Tip: {group.tip}")

    # --- one way of handling commands for every group (product, partner, customer, ...) ---

    def _get_actions(self, group: str) -> dict[str, Callable[[list[str]], None]]:
        """The actions each command group understands. New features add a group here."""
        return {
            "product": {
                "list": self._list_products,
                "add": self._add_product,
                "edit": self._edit_product,
                "archive": self._archive_product,
                "unarchive": self._unarchive_product,
            },
            "partner": {
                "list": self._list_partners,
                "add": self._add_partner,
                "rate": self._change_partner_rate,
            },
            "customer": {
                "list": self._list_customers,
                "add": self._add_customer,
            },
            "order": {
                "list": self._list_orders,
                "place": self._place_order,
                "show": self._show_order,
                "pay": self._pay_waiting_order,
                "cancel": self._cancel_order,
                "approve": self._approve_order,
                "reject": self._reject_order,
            },
            "invoice": {
                "list": self._list_invoices,
                "show": self._show_invoice,
            },
            "report": {
                "revenue": self._show_revenue_report,
                "commission": self._show_commission_report,
                "spend": self._show_spend_report,
            },
        }[group]

    def _run_action(self, group: str, arg: str) -> None:
        """Run "<group> <action> ...". No action: show the group's commands."""
        words = shlex.split(arg)
        actions = self._get_actions(group)
        if not words:
            self.do_help(group)
            return
        action = words[0].lower()
        action_args = [word.lower() if word.startswith("--") else word for word in words[1:]]
        if action not in actions:
            hint = _suggest_closest(action, list(actions), prefix=f"{group} ")
            print(f"Unknown action '{action}'.{hint}")
            if not hint:
                self.do_help(group)
            return
        actions[action](action_args)

    def _handle_plural_command(self, group: str, arg: str) -> None:
        """"partners" on its own lists them. Anything more: point to the one official form."""
        words = [word.lower() for word in shlex.split(arg)]
        if not words:
            self._get_actions(group)["list"]([])
            return
        if words[0] in self._get_actions(group):
            print(f"Did you mean: {group} {' '.join(words)}")
        elif words[0].startswith("--"):
            print(f"Did you mean: {group} list {' '.join(words)}")
        else:
            self._run_action(group, arg)  # gives the usual "Unknown action" message

    # --- session ---

    def do_login(self, arg: str) -> None:
        email = arg.strip() or input("Email: ").strip()
        password = getpass.getpass("Password: ")
        self.api.login(email, password)
        print(f"Logged in as {self.api.role.lower()}. Type 'help' to see your commands.")

    def do_logout(self, arg: str) -> None:
        self._forget_login()
        print("Logged out.")

    def do_exit(self, arg: str) -> bool:
        return True

    do_quit = do_exit

    def do_EOF(self, arg: str) -> bool:
        print()
        return True

    # --- picking a row from the last list ---

    @staticmethod
    def _ask_row_number(
        question: str,
        get_last_rows: Callable[[], list[dict[str, Any]]],
        show_page: Callable[[int], None],
        page: int = 1,
    ) -> tuple[str, int]:
        """Ask for a row of the page on screen; "n" and "p" turn the page and ask again.

        Returns the answer and the page it belongs to.
        """
        while True:
            has_next, has_previous = len(get_last_rows()) == PAGE_SIZE, page > 1
            hints = [*(["n: next page"] if has_next else []), *(["p: previous page"] if has_previous else [])]
            answer = input(f"{question}{f' ({', '.join(hints)})' if hints else ''}: ").strip()
            if answer.lower() == "n" and has_next:
                page += 1
                show_page(page)
            elif answer.lower() == "p" and has_previous:
                page -= 1
                show_page(page)
            elif answer and not get_last_rows():
                print("  This page is empty. Type p for the previous page.")
            else:
                return answer, page

    @classmethod
    def _pick_row(
        cls,
        args: list[str],
        get_last_rows: Callable[[], list[dict[str, Any]]],
        show_page: Callable[[int], None],
        example: str,
        list_command: str,
    ) -> dict[str, Any]:
        """Turn "2" (a row of the last list) into that item. No number: show the list and ask."""
        if len(args) > 1:
            raise ValueError(f"Give one row number, for example: {example}")
        if not args:
            show_page(1)
            if not get_last_rows():
                raise ValueError("There is nothing to choose from.")
            answer, _ = cls._ask_row_number("Row number", get_last_rows, show_page)
            args = [answer]
        choice = args[0]
        if not choice.isdigit():
            raise ValueError(f"Use the row number from the list, for example: {example}")
        rows = get_last_rows()
        if not rows:
            raise ValueError(f"Run '{list_command}' first, then use a row number from that list.")
        row_number = int(choice)
        if not 1 <= row_number <= len(rows):
            raise ValueError(f"Choose a row between 1 and {len(rows)}.")
        return rows[row_number - 1]

    # --- products ---

    def do_products(self, arg: str) -> None:
        self._handle_plural_command("product", arg)

    def do_product(self, arg: str) -> None:
        self._run_action("product", arg)

    def _list_products(
        self, args: list[str], archived_only: bool = False, choosing: bool = False
    ) -> None:
        _, page = _read_list_options(args, allow_all=True)
        include_archived = "--all" in args
        products = self.api.get(
            "/api/products",
            include_archived=include_archived,
            archived_only=archived_only,
            limit=PAGE_SIZE,
            offset=(page - 1) * PAGE_SIZE,
        )
        self._last_products = products
        if not products:
            print(_build_empty_message("archived products" if archived_only else "products", page))
            return
        rows = [
            [
                str(row_number),
                product["name"],
                format_rupees(product["price_paise"]),
                "/".join(mode.lower() for mode in product["payment_modes"]),
                "archived" if product["is_archived"] else "active",
            ]
            for row_number, product in enumerate(products, start=1)
        ]
        print(
            draw_table(
                ["#", "Name", "Price", "Payment", "Status"],
                rows,
                right_align=frozenset({0, 2}),
                max_width={1: 40},
            )
        )
        command = "product list --all" if include_archived else "product list"
        _print_page_note("products", command, page, len(products), choosing)

    def _pick_product(self, args: list[str], archived_only: bool = False) -> dict[str, Any]:
        return self._pick_row(
            args,
            lambda: self._last_products,
            lambda page: self._list_products(
                _build_page_args(page), archived_only=archived_only, choosing=True
            ),
            "product edit 2",
            "products",
        )

    def _add_product(self, args: list[str]) -> None:
        print("New product")
        body = {
            "name": input("  Name: "),
            "price_paise": parse_rupees(input("  Price in rupees: ")),
            "payment_modes": _parse_payment_modes(input("  Payment, online/offline/both: ")),
        }
        self._print_product("Created", self.api.post("/api/products", body))

    def _edit_product(self, args: list[str]) -> None:
        product = self._pick_product(args)
        print(f"Editing {product['name']} (press Enter to keep the current value)")

        # Send only what actually changed.
        body: dict[str, Any] = {}
        name = input(f"  Name [{product['name']}]: ").strip()
        if name and name != product["name"]:
            body["name"] = name
        price = input(f"  Price in rupees [{product['price_paise'] / 100:.2f}]: ").strip()
        if price and parse_rupees(price) != product["price_paise"]:
            body["price_paise"] = parse_rupees(price)
        modes = input(
            f"  Payment, online/offline/both [{_describe_payment_modes(product['payment_modes'])}]: "
        ).strip()
        if modes and _parse_payment_modes(modes) != product["payment_modes"]:
            body["payment_modes"] = _parse_payment_modes(modes)

        if not body:
            print("No changes made.")
            return
        self._print_product("Updated", self.api.patch(f"/api/products/{product['id']}", body))

    def _archive_product(self, args: list[str]) -> None:
        product = self._pick_product(args)
        self._print_product("Archived", self.api.post(f"/api/products/{product['id']}/archive"))

    def _unarchive_product(self, args: list[str]) -> None:
        product = self._pick_product(args, archived_only=True)
        if not product["is_archived"]:
            print(f"{product['name']} is already active.")
            return
        self._print_product("Unarchived", self.api.post(f"/api/products/{product['id']}/unarchive"))

    @staticmethod
    def _print_product(verb: str, product: dict[str, Any]) -> None:
        modes = "/".join(mode.lower() for mode in product["payment_modes"])
        print(f"{verb}: {product['name']}  {format_rupees(product['price_paise'])}  {modes}")

    # --- partners (admin) ---

    def do_partners(self, arg: str) -> None:
        self._handle_plural_command("partner", arg)

    def do_partner(self, arg: str) -> None:
        self._run_action("partner", arg)

    def _list_partners(self, args: list[str], choosing: bool = False) -> None:
        _, page = _read_list_options(args)
        partners = self.api.get("/api/partners", limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE)
        self._last_partners = partners
        if not partners:
            print("No partners yet." if page == 1 else _build_empty_message("partners", page))
            return
        rows = [
            [
                str(row_number),
                partner["full_name"],
                partner["email"],
                format_percent(partner["commission_bps"]),
                str(partner["customer_count"]),
                partner["address"],
            ]
            for row_number, partner in enumerate(partners, start=1)
        ]
        print(
            draw_table(
                ["#", "Name", "Email", "Commission", "Customers", "Address"],
                rows,
                right_align=frozenset({0, 3, 4}),
                max_width={5: ADDRESS_WIDTH},
            )
        )
        _print_page_note("partners", "partner list", page, len(partners), choosing)

    def _show_partners_to_choose(self, page: int) -> None:
        self._list_partners(_build_page_args(page), choosing=True)

    def _add_partner(self, args: list[str]) -> None:
        print("New partner")
        body = {
            "full_name": input("  Name: "),
            "email": input("  Email: "),
            "password": _ask_new_password(),
            "address": input("  Address: "),
            "commission_bps": parse_percent(input("  Commission %: ")),
        }
        created_partner = self.api.post("/api/partners", body)
        print(
            f"Created: {created_partner['full_name']}  {created_partner['email']}  "
            f"{format_percent(created_partner['commission_bps'])}"
        )

    def _change_partner_rate(self, args: list[str]) -> None:
        partner = self._pick_row(
            args, lambda: self._last_partners, self._show_partners_to_choose,
            "partner rate 2", "partners",
        )
        current_bps = partner["commission_bps"]
        print(f"Changing commission for {partner['full_name']} (press Enter to keep the current value)")
        answer = input(f"  Commission % [{current_bps / 100:.2f}]: ").strip()
        if not answer or parse_percent(answer) == current_bps:
            print("No changes made.")
            return
        updated_partner = self.api.patch(
            f"/api/partners/{partner['id']}/commission", {"commission_bps": parse_percent(answer)}
        )
        print(
            f"{updated_partner['full_name']}: {format_percent(current_bps)} -> "
            f"{format_percent(updated_partner['commission_bps'])}. "
            "New invoices use the new rate."
        )

    # --- customers (admin and partner) ---

    def do_customers(self, arg: str) -> None:
        self._handle_plural_command("customer", arg)

    def do_customer(self, arg: str) -> None:
        self._run_action("customer", arg)

    def _list_customers(self, args: list[str]) -> None:
        _, page = _read_list_options(args)
        customers = self.api.get("/api/customers", limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE)
        if not customers:
            print("No customers yet." if page == 1 else _build_empty_message("customers", page))
            return
        # Partners only ever see their own customers, so the Partner column is for admins.
        headers = ["#", "Name", "Email", *(["Partner"] if self._is_admin else []), "Address"]
        rows = [
            [
                str(row_number),
                customer["full_name"],
                customer["email"],
                *([customer["partner_name"] or EMPTY] if self._is_admin else []),
                customer["billing_address"],
            ]
            for row_number, customer in enumerate(customers, start=1)
        ]
        address_column = len(headers) - 1
        print(draw_table(headers, rows, right_align=frozenset({0}), max_width={address_column: ADDRESS_WIDTH}))
        _print_page_note("customers", "customer list", page, len(customers))

    def _add_customer(self, args: list[str]) -> None:
        print("New customer")
        body: dict[str, Any] = {
            "full_name": input("  Name: "),
            "email": input("  Email: "),
            "password": _ask_new_password(),
            "billing_address": input("  Billing address: "),
        }
        partner_name = None
        if self._is_admin:
            partner = self._ask_for_partner()
            if partner is not None:
                body["partner_id"] = partner["id"]
                partner_name = partner["full_name"]
        created_customer = self.api.post("/api/customers", body)
        owner = created_customer["partner_name"] or partner_name
        print(
            f"Created: {created_customer['full_name']}  {created_customer['email']}  "
            f"{'partner: ' + owner if owner else 'no partner'}"
        )

    def _ask_for_partner(self) -> dict[str, Any] | None:
        """Admins choose a partner for the new customer, or none."""
        self._show_partners_to_choose(1)
        if not self._last_partners:
            return None
        answer, _ = self._ask_row_number(
            "  Enter partner number, or press Enter for no partner",
            lambda: self._last_partners,
            self._show_partners_to_choose,
        )
        if not answer:
            return None
        if not answer.isdigit() or not 1 <= int(answer) <= len(self._last_partners):
            raise ValueError(f"Choose a partner between 1 and {len(self._last_partners)}, or press Enter.")
        return self._last_partners[int(answer) - 1]

    # --- orders ---

    def do_orders(self, arg: str) -> None:
        self._handle_plural_command("order", arg)

    def do_order(self, arg: str) -> None:
        self._run_action("order", arg)

    def _list_orders(
        self, args: list[str], empty_message: str | None = None, choosing: bool = False
    ) -> None:
        status, page = _read_list_options(args, allow_status=True)
        params: dict[str, Any] = {"limit": PAGE_SIZE, "offset": (page - 1) * PAGE_SIZE}
        if status:
            params["status"] = status
        orders = self.api.get("/api/orders", **params)
        self._last_orders = orders
        if not orders:
            default_message = f"No orders with status {status.lower()}." if status else "No orders."
            print(empty_message or default_message)
            return
        # Customers see only their own orders, so the Customer column is for admins and partners.
        headers = [
            "#", "Order", "Placed",
            *([] if self.api.role == "CUSTOMER" else ["Customer"]),
            *(["Partner"] if self._is_admin else []),
            "Status", "Payment", "Total",
        ]
        rows = [
            [
                str(row_number),
                order["number"],
                format_time(order["created_at"]),
                *([] if self.api.role == "CUSTOMER" else [order["customer_name"]]),
                *([order["partner_name"] or EMPTY] if self._is_admin else []),
                STATUS_WORDS[order["status"]],
                order["payment_mode"].lower(),
                format_rupees(order["total_paise"]),
            ]
            for row_number, order in enumerate(orders, start=1)
        ]
        print(draw_table(headers, rows, right_align=frozenset({0, len(headers) - 1})))
        _print_page_note("orders", "order list", page, len(orders), choosing, more_label="older ones")

    def _pick_order(self, args: list[str]) -> dict[str, Any]:
        return self._pick_row(
            args,
            lambda: self._last_orders,
            lambda page: self._list_orders(_build_page_args(page), choosing=True),
            "order show 2",
            "orders",
        )

    def _show_order(self, args: list[str]) -> None:
        order = self.api.get(f"/api/orders/{self._pick_order(args)['id']}")
        payment = order["payment_mode"].lower()
        if order["payment_reference"]:
            payment += f" (reference {order['payment_reference']})"
        details = [
            ("Status", STATUS_WORDS[order["status"]]),
            ("Placed", format_time(order["created_at"])),
            ("Payment", payment),
        ]
        if self.api.role != "CUSTOMER":
            details.append(("Customer", order["customer_name"]))
        if self._is_admin:
            details.append(("Partner", order["partner_name"] or EMPTY))
        print(draw_box(order["number"], _align_two_columns(details)))
        print(_build_order_lines_table(
            [(item["product_name"], item["quantity"], item["unit_price_paise"]) for item in order["items"]]
        ))

    def _place_order(self, args: list[str]) -> None:
        def show_page(page: int) -> None:
            self._list_products(_build_page_args(page), choosing=True)

        page = 1
        show_page(page)
        if not self._last_products:
            return
        print('New order (press Enter at "Product number" when you are done)')
        chosen_products: dict[str, dict[str, Any]] = {}  # product id -> product, from any page
        quantities: dict[str, int] = {}  # product id -> quantity; repeats are added together
        while True:
            choice, page = self._ask_row_number(
                "  Product number", lambda: self._last_products, show_page, page
            )
            if not choice:
                break
            products = self._last_products
            if not choice.isdigit() or not 1 <= int(choice) <= len(products):
                print(f"  Choose a product between 1 and {len(products)}.")
                continue
            product = products[int(choice) - 1]
            already_chosen = quantities.get(product["id"], 0)
            if already_chosen == MAX_QUANTITY:
                print(f"  You already have {MAX_QUANTITY} of {product['name']}, the most one order allows.")
                continue
            quantities[product["id"]] = already_chosen + _ask_quantity(already_chosen)
            chosen_products[product["id"]] = product
        if not quantities:
            print("No products chosen. Nothing was ordered.")
            return

        mode = _choose_payment_mode(list(chosen_products.values()))
        if mode is None:
            return
        print(f"Order summary (payment: {mode.lower()})")
        print(_build_order_lines_table(
            [
                (product["name"], quantities[product["id"]], product["price_paise"])
                for product in chosen_products.values()
            ]
        ))
        if not _confirm("Place this order?"):
            print("Nothing was ordered.")
            return

        order = self._submit_order(mode, quantities)
        print(f"Placed {order['number']}: {format_rupees(order['total_paise'])}, "
              f"{STATUS_WORDS[order['status']]}")
        if order["status"] == "PENDING_PAYMENT":
            if _confirm("Pay it now?"):
                self._finish_payment(order)
            else:
                print(f"{order['number']} is waiting for payment. Pay it later with: order pay")

    def _submit_order(self, mode: str, quantities: dict[str, int]) -> dict[str, Any]:
        body = {
            # One key per order: if the request is sent again, the server returns the same order.
            "client_order_id": str(uuid.uuid4()),
            "payment_mode": mode,
            "items": [{"product_id": product_id, "quantity": quantity} for product_id, quantity in quantities.items()],
        }
        try:
            return self.api.post("/api/orders", body)
        except ApiError as error:
            if error.code != "SERVER_UNREACHABLE":
                raise
            print("Connection lost. Trying once more with the same order key...")
            return self.api.post("/api/orders", body)

    def _cancel_order(self, args: list[str]) -> None:
        order = self._pick_order(args)
        if not _confirm(f"Cancel {order['number']} ({format_rupees(order['total_paise'])})?"):
            print("Nothing was changed.")
            return
        cancelled_order = self.api.post(f"/api/orders/{order['id']}/cancel")
        print(f"Cancelled {cancelled_order['number']}")

    # --- paying (simulated gateway) ---

    def _pay_waiting_order(self, args: list[str]) -> None:
        order = self._pick_row(
            args,
            lambda: self._last_orders,
            lambda page: self._list_orders(
                ["--status", "pending_payment", *_build_page_args(page)],
                empty_message="No orders are waiting for payment.",
                choosing=True,
            ),
            "order pay 2",
            "orders",
        )
        if order["status"] != "PENDING_PAYMENT":
            print(f"{order['number']} is not waiting for online payment.")
            return
        if not _confirm(f"Pay {order['number']} ({format_rupees(order['total_paise'])}) online?"):
            print("Nothing was changed.")
            return
        self._finish_payment(order)

    def _finish_payment(self, order: dict[str, Any]) -> None:
        """Ask the simulated gateway to finish paying; offer a fresh order if it fails."""
        outcome = _ask_simulated_result()
        result = self.api.post("/api/fake-gateway/pay", {"order_id": order["id"], "outcome": outcome})
        if result["order_status"] == "PAID":
            print(f"Paid {order['number']}. Invoice {result['invoice_number']} created.")
            return
        print(f"Payment failed for {order['number']}.")
        if _confirm("Place this order again and pay later?"):
            self._place_order_again(order)
        else:
            print("Nothing else was ordered.")

    def _place_order_again(self, failed_order: dict[str, Any]) -> None:
        """Place the same products again as a new order that waits for payment."""
        details = self.api.get(f"/api/orders/{failed_order['id']}")
        quantities = {item["product_id"]: item["quantity"] for item in details["items"]}
        order = self._submit_order(details["payment_mode"], quantities)
        print(f"Placed {order['number']} again. It is waiting for payment. "
              "Pay it later with: order pay")
        if order["total_paise"] != details["total_paise"]:
            print(f"Note: the total changed from {format_rupees(details['total_paise'])} to "
                  f"{format_rupees(order['total_paise'])} because prices changed.")

    # --- offline approval (admin) ---

    def _pick_waiting_for_approval(self, args: list[str], example: str) -> dict[str, Any] | None:
        order = self._pick_row(
            args,
            lambda: self._last_orders,
            lambda page: self._list_orders(
                ["--status", "pending_approval", *_build_page_args(page)],
                empty_message="No orders are waiting for approval.",
                choosing=True,
            ),
            example,
            "orders",
        )
        if order["status"] != "PENDING_APPROVAL":
            print(f"{order['number']} is not waiting for approval.")
            return None
        return order

    def _approve_order(self, args: list[str]) -> None:
        order = self._pick_waiting_for_approval(args, "order approve 2")
        if order is None:
            return
        question = f"Approve {order['number']} ({format_rupees(order['total_paise'])}) as paid?"
        if not _confirm(question):
            print("Nothing was changed.")
            return
        approved_order = self.api.post(f"/api/orders/{order['id']}/approve")
        print(f"Approved {approved_order['number']}. Invoice {approved_order['invoice_number']} created.")

    def _reject_order(self, args: list[str]) -> None:
        order = self._pick_waiting_for_approval(args, "order reject 2")
        if order is None:
            return
        reason = input("  Reason (optional): ").strip()
        if not _confirm(f"Reject {order['number']} ({format_rupees(order['total_paise'])})?"):
            print("Nothing was changed.")
            return
        body = {"reason": reason} if reason else None
        rejected_order = self.api.post(f"/api/orders/{order['id']}/reject", body)
        print(f"Rejected {rejected_order['number']}.")

    # --- reports ---

    def do_reports(self, arg: str) -> None:
        # Reports have no list, so "reports" alone shows the report commands.
        if not arg.strip():
            self.do_help("reports")
            return
        self._handle_plural_command("report", arg)

    def do_report(self, arg: str) -> None:
        self._run_action("report", arg)

    def _show_revenue_report(self, args: list[str]) -> None:
        month = _read_month(args)
        print(build_revenue_page(self.api.get("/api/reports/revenue", month=month)))

    def _show_commission_report(self, args: list[str]) -> None:
        month = _read_month(args)
        params: dict[str, Any] = {"month": month}
        if self._is_admin:
            # Admins choose whose commission to see, by row number.
            partner = self._pick_row(
                [], lambda: self._last_partners, self._show_partners_to_choose,
                "partner rate 2", "partners",
            )
            params["partner_id"] = partner["id"]
        print(build_commission_page(self.api.get("/api/reports/commission", **params)))

    def _show_spend_report(self, args: list[str]) -> None:
        # No month: all time. A month, like 2026-11: just that month.
        params = {"month": _read_month(args)} if args else {}
        print(build_spend_page(self.api.get("/api/reports/spend", **params)))

    # --- invoices ---

    def do_invoices(self, arg: str) -> None:
        self._handle_plural_command("invoice", arg)

    def do_invoice(self, arg: str) -> None:
        self._run_action("invoice", arg)

    def _list_invoices(self, args: list[str], choosing: bool = False) -> None:
        _, page = _read_list_options(args)
        invoices = self.api.get("/api/invoices", limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE)
        self._last_invoices = invoices
        if not invoices:
            print("No invoices.")
            return
        headers = [
            "#", "Invoice", "Issued", "Order",
            *([] if self.api.role == "CUSTOMER" else ["Customer"]),
            *(["Partner"] if self._is_admin else []),
            "Total",
        ]
        rows = [
            [
                str(row_number),
                invoice["number"],
                format_time(invoice["issued_at"]),
                invoice["order_number"],
                *([] if self.api.role == "CUSTOMER" else [invoice["billing_name"]]),
                *([invoice["partner_name"] or EMPTY] if self._is_admin else []),
                format_rupees(invoice["total_paise"]),
            ]
            for row_number, invoice in enumerate(invoices, start=1)
        ]
        print(draw_table(headers, rows, right_align=frozenset({0, len(headers) - 1})))
        _print_page_note("invoices", "invoice list", page, len(invoices), choosing, more_label="older ones")

    def _show_invoice(self, args: list[str]) -> None:
        chosen_invoice = self._pick_row(
            args,
            lambda: self._last_invoices,
            lambda page: self._list_invoices(_build_page_args(page), choosing=True),
            "invoice show 2",
            "invoices",
        )
        print(build_invoice_page(self.api.get(f"/api/invoices/{chosen_invoice['id']}")))


def _suggest_closest(word: str, choices: list[str], prefix: str = "") -> str:
    """" Did you mean: partner add" for a near miss, or "" if nothing is close."""
    closest_matches = difflib.get_close_matches(word, choices, n=1, cutoff=0.6)
    return f" Did you mean: {prefix}{closest_matches[0]}" if closest_matches else ""


def _build_order_lines_table(lines: list[tuple[str, int, int]]) -> str:
    """Product, quantity, price, amount and a total row. Used by the summary and by order show."""
    rows = [
        [name, str(quantity), format_rupees(price), format_rupees(price * quantity)]
        for name, quantity, price in lines
    ]
    total = sum(price * quantity for _, quantity, price in lines)
    rows.append(["Total", "", "", format_rupees(total)])
    return draw_table(
        ["Product", "Qty", "Price", "Amount"], rows,
        right_align=frozenset({1, 2, 3}), max_width={0: 40},
    )


def _confirm(question: str) -> bool:
    """Ask a yes/no question; only y or yes counts as yes."""
    return input(f"{question} (y/n): ").strip().lower() in {"y", "yes"}


def _ask_quantity(already_chosen: int) -> int:
    """Ask until the quantity fits what the order can still take. Enter means 1."""
    most_allowed = MAX_QUANTITY - already_chosen
    reminder = f" You already have {already_chosen} in this order." if already_chosen else ""
    while True:
        answer = input("  Quantity [1]: ").strip() or "1"
        if answer.isdigit() and 1 <= int(answer) <= most_allowed:
            return int(answer)
        print(f"  Enter a whole number from 1 to {most_allowed}.{reminder}")


def _choose_payment_mode(products: list[dict[str, Any]]) -> str | None:
    """Offer only the modes every chosen product allows. None: there is no such mode."""
    common_modes = set.intersection(*(set(product["payment_modes"]) for product in products))
    if not common_modes:
        print("These products have no payment mode in common. Place separate orders.")
        return None
    if len(common_modes) == 1:
        [mode] = common_modes
        print(f"  Payment: {mode.lower()} (the only option for these products)")
        return mode
    while True:
        answer = input("  Payment, online/offline: ").strip().upper()
        if answer in common_modes:
            return answer
        print("  Type online or offline.")


def _build_page_args(page: int) -> list[str]:
    return ["--page", str(page)]


def _build_empty_message(items: str, page: int) -> str:
    return f"No {items}." if page == 1 else f"No {items} on page {page}."


def _print_page_note(
    items: str, command: str, page: int, row_count: int, choosing: bool = False, more_label: str = "more"
) -> None:
    """After a full page, say which rows these are and how to see the next ones."""
    if row_count < PAGE_SIZE:
        return
    first_row = (page - 1) * PAGE_SIZE + 1
    # While choosing a row, the question itself offers the next page.
    hint = "" if choosing else f" Type '{command} --page {page + 1}' for {more_label}."
    print(f"Showing {items} {first_row}-{first_row + PAGE_SIZE - 1}.{hint}")


def _read_list_options(
    args: list[str], allow_status: bool = False, allow_all: bool = False
) -> tuple[str | None, int]:
    """Read --page <n>, and --status <name> or --all where the list supports them."""
    status, page = None, 1
    remaining_args = list(args)
    while remaining_args:
        option = remaining_args.pop(0).lower()
        if option == "--all" and allow_all:
            continue  # a plain switch with no value; the product list reads it
        value = remaining_args.pop(0) if remaining_args else ""
        if option == "--status" and allow_status:
            status = value.upper()
            if status not in STATUS_WORDS:
                status_names = ", ".join(status_name.lower() for status_name in STATUS_WORDS)
                raise ValueError(f"Unknown status '{value}'. Use one of: {status_names}")
        elif option == "--page":
            if not value.isdigit() or int(value) < 1:
                raise ValueError("Page must be a number from 1, for example: --page 2")
            page = int(value)
        else:
            other_options = [*(["--status"] if allow_status else []), *(["--all"] if allow_all else [])]
            allowed_options = " or ".join([*other_options, "--page"])
            raise ValueError(f"Unknown option '{option}'. Use {allowed_options}.")
    return status, page


def _read_month(args: list[str]) -> str:
    """The month given, like 2026-12, or this month (Indian time) if none."""
    if not args:
        return get_current_month()
    if len(args) > 1 or not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", args[0]):
        raise ValueError("Use a month like 2026-12.")
    return args[0]


def _ask_simulated_result() -> str:
    """The fake gateway lets you choose the outcome, so both paths can be shown."""
    while True:
        answer = input("Simulated gateway result, success/fail: ").strip().lower()
        if answer in {"success", "s"}:
            return "SUCCEEDED"
        if answer in {"fail", "f"}:
            return "FAILED"
        print("Type success or fail.")


def _ask_new_password() -> str:
    """Ask twice, hidden, so a typo doesn't lock the new user out."""
    password = getpass.getpass("  Password: ")
    if getpass.getpass("  Password again: ") != password:
        raise ValueError("The passwords do not match. Nothing was created.")
    return password


def _parse_payment_modes(text: str) -> list[str]:
    try:
        return PAYMENT_MODES_BY_WORD[text.strip().lower()]
    except KeyError:
        raise ValueError("Payment must be online, offline or both") from None


def _describe_payment_modes(modes: list[str]) -> str:
    """["ONLINE", "OFFLINE"] -> "both". The reverse of _parse_payment_modes()."""
    return next(word for word, value in PAYMENT_MODES_BY_WORD.items() if value == modes)
