"""The interactive console. Type "help" for the commands."""

import cmd
import getpass
import shlex
from dataclasses import dataclass
from typing import Any

from console.api import ApiClient, ApiError
from console.formatting import box, format_rupees, parse_rupees, table

MODES = {"online": ["ONLINE"], "offline": ["OFFLINE"], "both": ["ONLINE", "OFFLINE"]}

# --- Help: grouped, and showing each user only the commands their role can use ---

EVERYONE = frozenset({"ADMIN", "PARTNER", "CUSTOMER"})
ADMIN = frozenset({"ADMIN"})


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
        # The last list shown, so users can say "row 2" instead of typing an ID.
        self._last_products: list[dict[str, Any]] = []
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

    def default(self, line: str) -> None:
        print(f"Unknown command: {line.split()[0]}. Type 'help'.")

    def _update_prompt(self) -> None:
        who = f" {self.api.email} ({self.api.role.lower()})" if self.api.role else ""
        self.prompt = f"cloudex{who}> "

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

    # --- session ---

    def do_login(self, arg: str) -> None:
        email = arg.strip() or input("Email: ").strip()
        password = getpass.getpass("Password: ")
        self.api.login(email, password)
        print(f"Logged in as {self.api.role.lower()}. Type 'help' to see your commands.")

    def do_logout(self, arg: str) -> None:
        self.api.logout()
        self._last_products = []
        print("Logged out.")

    def do_exit(self, arg: str) -> bool:
        return True

    do_quit = do_exit

    def do_EOF(self, arg: str) -> bool:
        print()
        return True

    # --- products ---

    def do_products(self, arg: str) -> None:
        self._product_list(shlex.split(arg))

    def do_product(self, arg: str) -> None:
        words = shlex.split(arg)
        action, rest = (words[0], words[1:]) if words else ("", [])
        actions = {
            "list": self._product_list,
            "add": self._product_add,
            "edit": self._product_edit,
            "archive": self._product_archive,
            "unarchive": self._product_unarchive,
        }
        if action not in actions:
            self.do_help("products")
            return
        actions[action](rest)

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
        print(table(["#", "Name", "Price", "Payment", "Status"], rows, right_align=frozenset({0, 2})))

    def _pick_product(self, args: list[str], archived_only: bool = False) -> dict[str, Any]:
        """Turn "2" (a row of the last list) into a product. No number: show the list and ask."""
        if len(args) > 1:
            raise ValueError("Give one row number, for example: product edit 2")
        if not args:
            self._product_list([], archived_only=archived_only)
            if not self._last_products:
                raise ValueError("There is nothing to choose from.")
            args = [input("Row number: ").strip()]
        choice = args[0]
        if not choice.isdigit():
            raise ValueError("Use the row number from the list, for example: product edit 2")
        if not self._last_products:
            raise ValueError("Run 'products' first, then use a row number from that list.")
        number = int(choice)
        if not 1 <= number <= len(self._last_products):
            raise ValueError(f"Choose a row between 1 and {len(self._last_products)}.")
        return self._last_products[number - 1]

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


def _modes(text: str) -> list[str]:
    try:
        return MODES[text.strip().lower()]
    except KeyError:
        raise ValueError("Payment must be online, offline or both") from None


def _mode_word(modes: list[str]) -> str:
    """["ONLINE", "OFFLINE"] -> "both". The reverse of _modes()."""
    return next(word for word, value in MODES.items() if value == modes)
