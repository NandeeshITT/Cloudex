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
from console.invoice_page import invoice_page
from console.report_pages import commission_page, revenue_page, spend_page
from console.formatting import (
    EMPTY,
    box,
    current_month,
    format_percent,
    format_rupees,
    format_time,
    parse_percent,
    parse_rupees,
    table,
)

MODES = {"online": ["ONLINE"], "offline": ["OFFLINE"], "both": ["ONLINE", "OFFLINE"]}
ADDRESS_WIDTH = 30  # longer addresses wrap onto extra lines in tables
PAGE_SIZE = 50  # orders per page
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

    def visible_lines(self, role: str) -> list[HelpLine]:
        return [line for line in self.lines if role in line.roles]

    def summary(self, role: str) -> str:
        """"product list", "product add", "logout" -> "list, add, logout"."""
        words = [line.command.split()[1:2] or [line.command] for line in self.visible_lines(role)]
        return ", ".join(dict.fromkeys(word for [word] in words))


HELP_GROUPS = (
    HelpGroup(
        "products",
        "Products",
        (
            HelpLine("product list", "Active products"),
            HelpLine("product list --all", "Include archived", ADMIN),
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


def _two_columns(pairs: list[tuple[str, str]]) -> list[str]:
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
        self.intro = box("Cloudex", ["Billing and reseller console", "Type 'help' to begin"])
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
        hint = _did_you_mean(word, self._command_names())
        print(f"Unknown command '{word}'.{hint or ' Type help to see the commands.'}")

    def _command_names(self) -> list[str]:
        return [name[3:] for name in self.get_names() if name.startswith("do_") and name != "do_EOF"]

    def _update_prompt(self) -> None:
        who = f" {self.api.email} ({self.api.role.lower()})" if self.api.role else ""
        self.prompt = f"cloudex{who}> "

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
            print(box("Commands", _two_columns([(l.command, l.description) for l in LOGGED_OUT_HELP])))
            return
        if not topic:
            groups = [g for g in HELP_GROUPS if g.visible_lines(role)]
            print(box("Commands", _two_columns([(g.name, g.summary(role)) for g in groups])))
            print("Type 'help products' for details.")
            return
        group = next((g for g in HELP_GROUPS if topic in (g.name, g.name.rstrip("s"))), None)
        if group is None or not group.visible_lines(role):
            print(f"No help for '{topic}'. Type 'help' to see the topics.")
            return
        self._print_group(group)

    def _print_group(self, group: HelpGroup) -> None:
        role = self.api.role or ""
        lines = group.visible_lines(role)
        print(box(group.title, _two_columns([(l.command, l.description) for l in lines])))
        if group.tip and role in group.tip_roles:
            print(f"Tip: {group.tip}")

    # --- one way of handling commands for every group (product, partner, customer, ...) ---

    def _actions(self, group: str) -> dict[str, Callable[[list[str]], None]]:
        """The actions each command group understands. New features add a group here."""
        return {
            "product": {
                "list": self._product_list,
                "add": self._product_add,
                "edit": self._product_edit,
                "archive": self._product_archive,
                "unarchive": self._product_unarchive,
            },
            "partner": {
                "list": self._partner_list,
                "add": self._partner_add,
                "rate": self._partner_rate,
            },
            "customer": {
                "list": self._customer_list,
                "add": self._customer_add,
            },
            "order": {
                "list": self._order_list,
                "place": self._order_place,
                "show": self._order_show,
                "pay": self._order_pay,
                "cancel": self._order_cancel,
                "approve": self._order_approve,
                "reject": self._order_reject,
            },
            "invoice": {
                "list": self._invoice_list,
                "show": self._invoice_show,
            },
            "report": {
                "revenue": self._report_revenue,
                "commission": self._report_commission,
                "spend": self._report_spend,
            },
        }[group]

    def _dispatch(self, group: str, arg: str) -> None:
        """Run "<group> <action> ...". No action: show the group's commands."""
        words = shlex.split(arg)
        actions = self._actions(group)
        if not words:
            self.do_help(group)
            return
        action = words[0].lower()
        rest = [word.lower() if word.startswith("--") else word for word in words[1:]]
        if action not in actions:
            hint = _did_you_mean(action, list(actions), prefix=f"{group} ")
            print(f"Unknown action '{action}'.{hint}")
            if not hint:
                self.do_help(group)
            return
        actions[action](rest)

    def _plural(self, group: str, arg: str) -> None:
        """"partners" on its own lists them. Anything more: point to the one official form."""
        words = [word.lower() for word in shlex.split(arg)]
        if not words:
            self._actions(group)["list"]([])
            return
        if words[0] in self._actions(group):
            print(f"Did you mean: {group} {' '.join(words)}")
        elif words[0].startswith("--"):
            print(f"Did you mean: {group} list {' '.join(words)}")
        else:
            self._dispatch(group, arg)  # gives the usual "Unknown action" message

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
    def _pick(
        args: list[str],
        last: Callable[[], list[dict[str, Any]]],
        show_list: Callable[[], None],
        example: str,
        list_command: str,
    ) -> dict[str, Any]:
        """Turn "2" (a row of the last list) into that item. No number: show the list and ask."""
        if len(args) > 1:
            raise ValueError(f"Give one row number, for example: {example}")
        if not args:
            show_list()
            if not last():
                raise ValueError("There is nothing to choose from.")
            args = [input("Row number: ").strip()]
        choice = args[0]
        if not choice.isdigit():
            raise ValueError(f"Use the row number from the list, for example: {example}")
        rows = last()
        if not rows:
            raise ValueError(f"Run '{list_command}' first, then use a row number from that list.")
        number = int(choice)
        if not 1 <= number <= len(rows):
            raise ValueError(f"Choose a row between 1 and {len(rows)}.")
        return rows[number - 1]

    # --- products ---

    def do_products(self, arg: str) -> None:
        self._plural("product", arg)

    def do_product(self, arg: str) -> None:
        self._dispatch("product", arg)

    def _product_list(self, args: list[str], archived_only: bool = False) -> None:
        include_archived = "--all" in args or archived_only
        products = self.api.get("/api/products", include_archived=include_archived)
        if archived_only:
            products = [p for p in products if p["is_archived"]]
        self._last_products = products
        if not products:
            print("No archived products." if archived_only else "No products.")
            return
        rows = [
            [
                str(number),
                p["name"],
                format_rupees(p["price_paise"]),
                "/".join(m.lower() for m in p["payment_modes"]),
                "archived" if p["is_archived"] else "active",
            ]
            for number, p in enumerate(products, start=1)
        ]
        print(
            table(
                ["#", "Name", "Price", "Payment", "Status"],
                rows,
                right_align=frozenset({0, 2}),
                max_width={1: 40},
            )
        )

    def _pick_product(self, args: list[str], archived_only: bool = False) -> dict[str, Any]:
        return self._pick(
            args,
            lambda: self._last_products,
            lambda: self._product_list([], archived_only=archived_only),
            "product edit 2",
            "products",
        )

    def _product_add(self, args: list[str]) -> None:
        print("New product")
        body = {
            "name": input("  Name: "),
            "price_paise": parse_rupees(input("  Price in rupees: ")),
            "payment_modes": _modes(input("  Payment, online/offline/both: ")),
        }
        self._print_product("Created", self.api.post("/api/products", body))

    def _product_edit(self, args: list[str]) -> None:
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
            f"  Payment, online/offline/both [{_mode_word(product['payment_modes'])}]: "
        ).strip()
        if modes and _modes(modes) != product["payment_modes"]:
            body["payment_modes"] = _modes(modes)

        if not body:
            print("No changes made.")
            return
        self._print_product("Updated", self.api.patch(f"/api/products/{product['id']}", body))

    def _product_archive(self, args: list[str]) -> None:
        product = self._pick_product(args)
        self._print_product("Archived", self.api.post(f"/api/products/{product['id']}/archive"))

    def _product_unarchive(self, args: list[str]) -> None:
        product = self._pick_product(args, archived_only=True)
        if not product["is_archived"]:
            print(f"{product['name']} is already active.")
            return
        self._print_product("Unarchived", self.api.post(f"/api/products/{product['id']}/unarchive"))

    @staticmethod
    def _print_product(verb: str, p: dict[str, Any]) -> None:
        modes = "/".join(m.lower() for m in p["payment_modes"])
        print(f"{verb}: {p['name']}  {format_rupees(p['price_paise'])}  {modes}")

    # --- partners (admin) ---

    def do_partners(self, arg: str) -> None:
        self._plural("partner", arg)

    def do_partner(self, arg: str) -> None:
        self._dispatch("partner", arg)

    def _partner_list(self, args: list[str]) -> None:
        partners = self.api.get("/api/partners")
        self._last_partners = partners
        if not partners:
            print("No partners yet.")
            return
        rows = [
            [
                str(number),
                p["full_name"],
                p["email"],
                format_percent(p["commission_bps"]),
                str(p["customer_count"]),
                p["address"],
            ]
            for number, p in enumerate(partners, start=1)
        ]
        print(
            table(
                ["#", "Name", "Email", "Commission", "Customers", "Address"],
                rows,
                right_align=frozenset({0, 3, 4}),
                max_width={5: ADDRESS_WIDTH},
            )
        )

    def _partner_add(self, args: list[str]) -> None:
        print("New partner")
        body = {
            "full_name": input("  Name: "),
            "email": input("  Email: "),
            "password": _new_password(),
            "address": input("  Address: "),
            "commission_bps": parse_percent(input("  Commission %: ")),
        }
        p = self.api.post("/api/partners", body)
        print(f"Created: {p['full_name']}  {p['email']}  {format_percent(p['commission_bps'])}")

    def _partner_rate(self, args: list[str]) -> None:
        partner = self._pick(
            args, lambda: self._last_partners, lambda: self._partner_list([]),
            "partner rate 2", "partners",
        )
        current = partner["commission_bps"]
        print(f"Changing commission for {partner['full_name']} (press Enter to keep the current value)")
        answer = input(f"  Commission % [{current / 100:.2f}]: ").strip()
        if not answer or parse_percent(answer) == current:
            print("No changes made.")
            return
        p = self.api.patch(
            f"/api/partners/{partner['id']}/commission", {"commission_bps": parse_percent(answer)}
        )
        print(
            f"{p['full_name']}: {format_percent(current)} -> {format_percent(p['commission_bps'])}. "
            "New invoices use the new rate."
        )

    # --- customers (admin and partner) ---

    def do_customers(self, arg: str) -> None:
        self._plural("customer", arg)

    def do_customer(self, arg: str) -> None:
        self._dispatch("customer", arg)

    def _customer_list(self, args: list[str]) -> None:
        customers = self.api.get("/api/customers")
        if not customers:
            print("No customers yet.")
            return
        # Partners only ever see their own customers, so the Partner column is for admins.
        headers = ["#", "Name", "Email", *(["Partner"] if self._is_admin else []), "Address"]
        rows = [
            [
                str(number),
                c["full_name"],
                c["email"],
                *([c["partner_name"] or EMPTY] if self._is_admin else []),
                c["billing_address"],
            ]
            for number, c in enumerate(customers, start=1)
        ]
        address_column = len(headers) - 1
        print(table(headers, rows, right_align=frozenset({0}), max_width={address_column: ADDRESS_WIDTH}))

    def _customer_add(self, args: list[str]) -> None:
        print("New customer")
        body: dict[str, Any] = {
            "full_name": input("  Name: "),
            "email": input("  Email: "),
            "password": _new_password(),
            "billing_address": input("  Billing address: "),
        }
        partner_name = None
        if self._is_admin:
            partner = self._ask_partner()
            if partner is not None:
                body["partner_id"] = partner["id"]
                partner_name = partner["full_name"]
        c = self.api.post("/api/customers", body)
        owner = c["partner_name"] or partner_name
        print(f"Created: {c['full_name']}  {c['email']}  {'partner: ' + owner if owner else 'no partner'}")

    def _ask_partner(self) -> dict[str, Any] | None:
        """Admins choose a partner for the new customer, or none."""
        self._partner_list([])
        if not self._last_partners:
            return None
        answer = input("  Enter partner number, or press Enter for no partner: ").strip()
        if not answer:
            return None
        if not answer.isdigit() or not 1 <= int(answer) <= len(self._last_partners):
            raise ValueError(f"Choose a partner between 1 and {len(self._last_partners)}, or press Enter.")
        return self._last_partners[int(answer) - 1]

    # --- orders ---

    def do_orders(self, arg: str) -> None:
        self._plural("order", arg)

    def do_order(self, arg: str) -> None:
        self._dispatch("order", arg)

    def _order_list(self, args: list[str], empty_message: str | None = None) -> None:
        status, page = _list_options(args, allow_status=True)
        params: dict[str, Any] = {"limit": PAGE_SIZE, "offset": (page - 1) * PAGE_SIZE}
        if status:
            params["status"] = status
        orders = self.api.get("/api/orders", **params)
        self._last_orders = orders
        if not orders:
            default = f"No orders with status {status.lower()}." if status else "No orders."
            print(empty_message or default)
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
                str(number),
                o["number"],
                format_time(o["created_at"]),
                *([] if self.api.role == "CUSTOMER" else [o["customer_name"]]),
                *([o["partner_name"] or EMPTY] if self._is_admin else []),
                STATUS_WORDS[o["status"]],
                o["payment_mode"].lower(),
                format_rupees(o["total_paise"]),
            ]
            for number, o in enumerate(orders, start=1)
        ]
        print(table(headers, rows, right_align=frozenset({0, len(headers) - 1})))
        first = (page - 1) * PAGE_SIZE + 1
        if len(orders) == PAGE_SIZE:
            print(f"Showing orders {first}-{first + PAGE_SIZE - 1}. "
                  f"Type 'order list --page {page + 1}' for older ones.")

    def _pick_order(self, args: list[str]) -> dict[str, Any]:
        return self._pick(
            args, lambda: self._last_orders, lambda: self._order_list([]), "order show 2", "orders"
        )

    def _order_show(self, args: list[str]) -> None:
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
        print(box(order["number"], _two_columns(details)))
        print(_order_lines_table(
            [(i["product_name"], i["quantity"], i["unit_price_paise"]) for i in order["items"]]
        ))

    def _order_place(self, args: list[str]) -> None:
        self._product_list([])
        products = self._last_products
        if not products:
            return
        print('New order (press Enter at "Product number" when you are done)')
        quantities: dict[str, int] = {}  # product id -> quantity; repeats are added together
        while True:
            choice = input("  Product number: ").strip()
            if not choice:
                break
            if not choice.isdigit() or not 1 <= int(choice) <= len(products):
                print(f"  Choose a product between 1 and {len(products)}.")
                continue
            product = products[int(choice) - 1]
            quantities[product["id"]] = quantities.get(product["id"], 0) + _ask_quantity()
        if not quantities:
            print("No products chosen. Nothing was ordered.")
            return

        chosen = [p for p in products if p["id"] in quantities]
        mode = _choose_payment_mode(chosen)
        if mode is None:
            return
        print(f"Order summary (payment: {mode.lower()})")
        print(_order_lines_table(
            [(p["name"], quantities[p["id"]], p["price_paise"]) for p in chosen]
        ))
        if not _confirm("Place this order?"):
            print("Nothing was ordered.")
            return

        order = self._submit_order(mode, quantities)
        print(f"Placed {order['number']}: {format_rupees(order['total_paise'])}, "
              f"{STATUS_WORDS[order['status']]}")
        if order["status"] == "PENDING_PAYMENT":
            if _confirm("Pay it now?"):
                self._pay(order)
            else:
                print(f"{order['number']} is waiting for payment. Pay it later with: order pay")

    def _submit_order(self, mode: str, quantities: dict[str, int]) -> dict[str, Any]:
        body = {
            # One key per order: if the request is sent again, the server returns the same order.
            "client_order_id": str(uuid.uuid4()),
            "payment_mode": mode,
            "items": [{"product_id": pid, "quantity": qty} for pid, qty in quantities.items()],
        }
        try:
            return self.api.post("/api/orders", body)
        except ApiError as error:
            if error.code != "SERVER_UNREACHABLE":
                raise
            print("Connection lost. Trying once more with the same order key...")
            return self.api.post("/api/orders", body)

    def _order_cancel(self, args: list[str]) -> None:
        order = self._pick_order(args)
        if not _confirm(f"Cancel {order['number']} ({format_rupees(order['total_paise'])})?"):
            print("Nothing was changed.")
            return
        cancelled = self.api.post(f"/api/orders/{order['id']}/cancel")
        print(f"Cancelled {cancelled['number']}")

    # --- paying (simulated gateway) ---

    def _order_pay(self, args: list[str]) -> None:
        order = self._pick(
            args,
            lambda: self._last_orders,
            lambda: self._order_list(
                ["--status", "pending_payment"], empty_message="No orders are waiting for payment."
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
        self._pay(order)

    def _pay(self, order: dict[str, Any]) -> None:
        """Ask the simulated gateway to finish paying; offer a fresh order if it fails."""
        outcome = _ask_simulated_result()
        result = self.api.post("/api/fake-gateway/pay", {"order_id": order["id"], "outcome": outcome})
        if result["order_status"] == "PAID":
            print(f"Paid {order['number']}. Invoice {result['invoice_number']} created.")
            return
        print(f"Payment failed for {order['number']}.")
        if _confirm("Place this order again and pay later?"):
            self._reorder(order)
        else:
            print("Nothing else was ordered.")

    def _reorder(self, failed: dict[str, Any]) -> None:
        """Place the same products again as a new order that waits for payment."""
        details = self.api.get(f"/api/orders/{failed['id']}")
        quantities = {item["product_id"]: item["quantity"] for item in details["items"]}
        order = self._submit_order(details["payment_mode"], quantities)
        print(f"Placed {order['number']} again. It is waiting for payment. "
              "Pay it later with: order pay")
        if order["total_paise"] != details["total_paise"]:
            print(f"Note: the total changed from {format_rupees(details['total_paise'])} to "
                  f"{format_rupees(order['total_paise'])} because prices changed.")

    # --- offline approval (admin) ---

    def _pick_waiting_for_approval(self, args: list[str], example: str) -> dict[str, Any] | None:
        order = self._pick(
            args,
            lambda: self._last_orders,
            lambda: self._order_list(
                ["--status", "pending_approval"], empty_message="No orders are waiting for approval."
            ),
            example,
            "orders",
        )
        if order["status"] != "PENDING_APPROVAL":
            print(f"{order['number']} is not waiting for approval.")
            return None
        return order

    def _order_approve(self, args: list[str]) -> None:
        order = self._pick_waiting_for_approval(args, "order approve 2")
        if order is None:
            return
        question = f"Approve {order['number']} ({format_rupees(order['total_paise'])}) as paid?"
        if not _confirm(question):
            print("Nothing was changed.")
            return
        approved = self.api.post(f"/api/orders/{order['id']}/approve")
        print(f"Approved {approved['number']}. Invoice {approved['invoice_number']} created.")

    def _order_reject(self, args: list[str]) -> None:
        order = self._pick_waiting_for_approval(args, "order reject 2")
        if order is None:
            return
        reason = input("  Reason (optional): ").strip()
        if not _confirm(f"Reject {order['number']} ({format_rupees(order['total_paise'])})?"):
            print("Nothing was changed.")
            return
        body = {"reason": reason} if reason else None
        rejected = self.api.post(f"/api/orders/{order['id']}/reject", body)
        print(f"Rejected {rejected['number']}.")

    # --- reports ---

    def do_reports(self, arg: str) -> None:
        # Reports have no list, so "reports" alone shows the report commands.
        if not arg.strip():
            self.do_help("reports")
            return
        self._plural("report", arg)

    def do_report(self, arg: str) -> None:
        self._dispatch("report", arg)

    def _report_revenue(self, args: list[str]) -> None:
        month = _month_from(args)
        print(revenue_page(self.api.get("/api/reports/revenue", month=month)))

    def _report_commission(self, args: list[str]) -> None:
        month = _month_from(args)
        params: dict[str, Any] = {"month": month}
        if self._is_admin:
            # Admins choose whose commission to see, by row number.
            partner = self._pick(
                [], lambda: self._last_partners, lambda: self._partner_list([]),
                "partner rate 2", "partners",
            )
            params["partner_id"] = partner["id"]
        print(commission_page(self.api.get("/api/reports/commission", **params)))

    def _report_spend(self, args: list[str]) -> None:
        # No month: all time. A month, like 2026-11: just that month.
        params = {"month": _month_from(args)} if args else {}
        print(spend_page(self.api.get("/api/reports/spend", **params)))

    # --- invoices ---

    def do_invoices(self, arg: str) -> None:
        self._plural("invoice", arg)

    def do_invoice(self, arg: str) -> None:
        self._dispatch("invoice", arg)

    def _invoice_list(self, args: list[str]) -> None:
        _, page = _list_options(args, allow_status=False)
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
                str(number),
                i["number"],
                format_time(i["issued_at"]),
                i["order_number"],
                *([] if self.api.role == "CUSTOMER" else [i["billing_name"]]),
                *([i["partner_name"] or EMPTY] if self._is_admin else []),
                format_rupees(i["total_paise"]),
            ]
            for number, i in enumerate(invoices, start=1)
        ]
        print(table(headers, rows, right_align=frozenset({0, len(headers) - 1})))
        first = (page - 1) * PAGE_SIZE + 1
        if len(invoices) == PAGE_SIZE:
            print(f"Showing invoices {first}-{first + PAGE_SIZE - 1}. "
                  f"Type 'invoice list --page {page + 1}' for older ones.")

    def _invoice_show(self, args: list[str]) -> None:
        chosen = self._pick(
            args, lambda: self._last_invoices, lambda: self._invoice_list([]),
            "invoice show 2", "invoices",
        )
        print(invoice_page(self.api.get(f"/api/invoices/{chosen['id']}")))


def _did_you_mean(word: str, choices: list[str], prefix: str = "") -> str:
    """" Did you mean: partner add" for a near miss, or "" if nothing is close."""
    close = difflib.get_close_matches(word, choices, n=1, cutoff=0.6)
    return f" Did you mean: {prefix}{close[0]}" if close else ""


def _order_lines_table(lines: list[tuple[str, int, int]]) -> str:
    """Product, quantity, price, amount and a total row. Used by the summary and by order show."""
    rows = [
        [name, str(quantity), format_rupees(price), format_rupees(price * quantity)]
        for name, quantity, price in lines
    ]
    total = sum(price * quantity for _, quantity, price in lines)
    rows.append(["Total", "", "", format_rupees(total)])
    return table(
        ["Product", "Qty", "Price", "Amount"], rows,
        right_align=frozenset({1, 2, 3}), max_width={0: 40},
    )


def _confirm(question: str) -> bool:
    """Ask a yes/no question; only y or yes counts as yes."""
    return input(f"{question} (y/n): ").strip().lower() in {"y", "yes"}


def _ask_quantity() -> int:
    """Ask until a whole number from 1 to the maximum is given. Enter means 1."""
    while True:
        text = input("  Quantity [1]: ").strip() or "1"
        if text.isdigit() and 1 <= int(text) <= MAX_QUANTITY:
            return int(text)
        print(f"  Enter a whole number from 1 to {MAX_QUANTITY}.")


def _choose_payment_mode(products: list[dict[str, Any]]) -> str | None:
    """Offer only the modes every chosen product allows. None: there is no such mode."""
    common = set.intersection(*(set(p["payment_modes"]) for p in products))
    if not common:
        print("These products have no payment mode in common. Place separate orders.")
        return None
    if len(common) == 1:
        [mode] = common
        print(f"  Payment: {mode.lower()} (the only option for these products)")
        return mode
    while True:
        answer = input("  Payment, online/offline: ").strip().upper()
        if answer in common:
            return answer
        print("  Type online or offline.")


def _list_options(args: list[str], allow_status: bool) -> tuple[str | None, int]:
    """Read --page <n>, and --status <name> where the list supports it."""
    status, page = None, 1
    rest = list(args)
    while rest:
        option = rest.pop(0).lower()
        value = rest.pop(0) if rest else ""
        if option == "--status" and allow_status:
            status = value.upper()
            if status not in STATUS_WORDS:
                names = ", ".join(name.lower() for name in STATUS_WORDS)
                raise ValueError(f"Unknown status '{value}'. Use one of: {names}")
        elif option == "--page":
            if not value.isdigit() or int(value) < 1:
                raise ValueError("Page must be a number from 1, for example: --page 2")
            page = int(value)
        else:
            allowed = "--status or --page" if allow_status else "--page"
            raise ValueError(f"Unknown option '{option}'. Use {allowed}.")
    return status, page


def _month_from(args: list[str]) -> str:
    """The month given, like 2026-12, or this month (Indian time) if none."""
    if not args:
        return current_month()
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


def _new_password() -> str:
    """Ask twice, hidden, so a typo doesn't lock the new user out."""
    first = getpass.getpass("  Password: ")
    if getpass.getpass("  Password again: ") != first:
        raise ValueError("The passwords do not match. Nothing was created.")
    return first


def _modes(text: str) -> list[str]:
    try:
        return MODES[text.strip().lower()]
    except KeyError:
        raise ValueError("Payment must be online, offline or both") from None


def _mode_word(modes: list[str]) -> str:
    """["ONLINE", "OFFLINE"] -> "both". The reverse of _modes()."""
    return next(word for word, value in MODES.items() if value == modes)
