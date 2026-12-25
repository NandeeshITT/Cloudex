"""The interactive console. Type "help" for the commands."""

import cmd
import difflib
import getpass
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from console.api import ApiClient, ApiError
from console.formatting import (
    EMPTY,
    box,
    format_percent,
    format_rupees,
    parse_percent,
    parse_rupees,
    table,
)

MODES = {"online": ["ONLINE"], "offline": ["OFFLINE"], "both": ["ONLINE", "OFFLINE"]}
ADDRESS_WIDTH = 30  # longer addresses wrap onto extra lines in tables

# --- Help: grouped, and showing each user only the commands their role can use ---

EVERYONE = frozenset({"ADMIN", "PARTNER", "CUSTOMER"})
ADMIN = frozenset({"ADMIN"})
ADMIN_OR_PARTNER = frozenset({"ADMIN", "PARTNER"})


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
        self.intro = box("Cloudex", ["Billing and reseller console", "Type 'help' to begin"])
        self._update_prompt()

    # --- plumbing ---

    def onecmd(self, line: str) -> bool:
        """Run one command, printing API errors instead of crashing."""
        try:
            return super().onecmd(line)
        except ApiError as error:
            print(f"Error [{error.code}]: {error.message}")
        except ValueError as error:
            print(f"Error: {error}")
        return False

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
        self.api.logout()
        self._last_products = []
        self._last_partners = []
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


def _did_you_mean(word: str, choices: list[str], prefix: str = "") -> str:
    """" Did you mean: partner add" for a near miss, or "" if nothing is close."""
    close = difflib.get_close_matches(word, choices, n=1, cutoff=0.6)
    return f" Did you mean: {prefix}{close[0]}" if close else ""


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
