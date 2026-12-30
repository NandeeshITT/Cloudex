# Cloudex

A billing and reseller commerce backend with a console client.

An **admin** sells fixed-price products, either directly to **customers** or through **partners** (resellers). Customers pay online (through a simulated payment gateway) or offline (bank transfer or cash, approved by the admin). Every paid order gets an immutable invoice with a gap-free number, and the partner who made the sale earns commission recorded in a ledger. Each role sees only the data it is entitled to.

The design is explained in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## What it does

| Role | Can do |
|---|---|
| **Admin** | Manage products (add, edit, archive, unarchive) and partners (commission rates); create customers; see every order and invoice; approve or reject offline orders; monthly revenue and commission reports |
| **Partner** | Create their own customers; see only their customers, those customers' orders and invoices, and their own commission |
| **Customer** | Browse products; place, pay and cancel orders; see their own orders, invoices and spending |

Correctness rules that are enforced and tested:

- **Order state machine**: `PENDING_PAYMENT → PAID | FAILED | CANCELLED` and `PENDING_APPROVAL → PAID | REJECTED | CANCELLED`; everything else is refused.
- **Price snapshots**: an order copies each product's name and price, so editing a product never changes past orders or invoices.
- **Gap-free invoice numbers** (`INV/2627/000001`, per Indian financial year), even when many payments arrive at once.
- **Duplicate-safe payment callback**: the same gateway event delivered many times creates exactly one invoice and one commission entry.
- **Commission ledger**: each entry stores the rate it used, so changing a partner's rate never rewrites past earnings.
- **Role-scoped access**: scope comes from the login token, never from the request; records outside your scope return 404, not 403.
- **Monthly reports in Indian time**: an invoice at 00:30 IST on the 1st belongs to the new month.
- **Money as integers**: amounts are whole paise and rates are basis points (10% = 1000 bps); there is no floating-point arithmetic.

## A short tour of the console

```
cloudex> login ravi@example.com
Password:
Logged in as customer. Type 'help' to see your commands.

cloudex ravi@example.com (customer)> order place
...
Order summary (payment: online)
┌─────────────────────────┬─────┬─────────────┬──────────────┐
│ Product                 │ Qty │       Price │       Amount │
├─────────────────────────┼─────┼─────────────┼──────────────┤
│ Cloud Backup 12 months  │   2 │ Rs 4,999.00 │  Rs 9,998.00 │
│ Email Hosting 12 months │   1 │ Rs 1,199.00 │  Rs 1,199.00 │
│ Total                   │     │             │ Rs 11,197.00 │
└─────────────────────────┴─────┴─────────────┴──────────────┘
Place this order? (y/n): y
Placed ORD/000007: Rs 11,197.00, waiting for payment
Pay it now? (y/n): y
Simulated gateway result, success/fail: success
Paid ORD/000007. Invoice INV/2627/000001 created.

cloudex ravi@example.com (customer)> invoice show 1
```

`invoice show` and the reports (`report revenue`, `report commission`, `report spend`) are printed as framed pages.

## Using help

Help has two levels, and it only ever shows the commands **your role** can use:

- **`help`** lists the command groups, one line each, with the actions in each group.
- **`help <group>`** (for example `help reports` or `help orders`) lists every command in that group, with a short description and examples.

Before you log in, `help` shows only `login` and `exit`. A group can be named in the singular or the plural: `help report` and `help reports` are the same. Typing a group on its own with no action, such as `order`, also shows that group's commands.

### Admin

```
cloudex admin@example.com (admin)> help
┌─ Commands ───────────────────────────────────────┐
│ products     list, add, edit, archive, unarchive │
│ partners     list, add, rate                     │
│ customers    list, add                           │
│ orders       list, show, approve, reject         │
│ invoices     list, show                          │
│ reports      revenue, commission                 │
│ account      logout, exit                        │
└──────────────────────────────────────────────────┘
Type 'help products' for details.

cloudex admin@example.com (admin)> help reports
┌─ Reports ─────────────────────────────────────────────────┐
│ report revenue               This month's revenue         │
│ report revenue 2026-12       Revenue for another month    │
│ report commission            Commission earned this month │
│ report commission 2026-12    Commission for another month │
└───────────────────────────────────────────────────────────┘
```

### Partner

```
cloudex north@example.com (partner)> help
┌─ Commands ────────────────┐
│ products     list         │
│ customers    list, add    │
│ orders       list, show   │
│ invoices     list, show   │
│ reports      commission   │
│ account      logout, exit │
└───────────────────────────┘
Type 'help products' for details.

cloudex north@example.com (partner)> help customers
┌─ Customers ─────────────────────────────────────┐
│ customer list             Customers you can see │
│ customer list --page 2    More customers        │
│ customer add              Add a customer        │
└─────────────────────────────────────────────────┘
```

### Customer

```
cloudex ravi@example.com (customer)> help
┌─ Commands ─────────────────────────────────┐
│ products    list                           │
│ orders      list, place, show, pay, cancel │
│ invoices    list, show                     │
│ reports     spend                          │
│ account     logout, exit                   │
└────────────────────────────────────────────┘
Type 'help products' for details.

cloudex ravi@example.com (customer)> help orders
┌─ Orders ────────────────────────────────────────────────────────────────────────┐
│ order list                              Orders you can see, newest first        │
│ order list --status pending_approval    Only orders with that status            │
│ order list --page 2                     Older orders                            │
│ order place                             Place an order                          │
│ order show                              Order details                           │
│ order pay                               Pay an online order (simulated gateway) │
│ order cancel                            Cancel an unpaid order                  │
└─────────────────────────────────────────────────────────────────────────────────┘
Tip: Add a row number to skip the list, e.g. order show 2
```

Commands that work on one item (`order show`, `product edit`, `partner rate` and so on) show the list and ask for a row number. Adding the row number skips the question: `order show 2`. Lists show 50 rows at a time: add `--page 2` for the next ones, or type `n` and `p` to turn the page while choosing a row. Command words ignore capitals, and a near miss gets a suggestion: `partners add` answers `Did you mean: partner add`.

## Tech stack

- Python 3.14, FastAPI, Pydantic
- PostgreSQL, SQLAlchemy (sync), Alembic
- argon2 password hashing, JWT login tokens
- pytest
- The console client uses only the standard library (`cmd`) and an HTTP client

## Project layout

```
app/
  api/           HTTP routers: parse requests, call a service, shape responses
  schemas/       request/response models and validation
  services/      use cases; each one owns its database transaction
  domain/        pure business rules (state machine, commission, numbering, periods)
  repositories/  database queries, behind typing.Protocol interfaces
  adapters/      password hashing and tokens, payment gateway, HMAC signing, clock
  db/            SQLAlchemy models and session
console/         console client: talks to the API over HTTP, holds no business rules
migrations/      Alembic migrations
scripts/         sample data
tests/
  unit/          pure logic and the console, no database
  integration/   the API against a real PostgreSQL database
docs/            architecture and design notes
```

## Local setup

Prerequisites: Python 3.14 and PostgreSQL running locally.

1. Create a database user and two databases (one for development, one for tests):

   ```sql
   CREATE ROLE cloudex WITH LOGIN PASSWORD '<your password>';
   CREATE DATABASE cloudex OWNER cloudex;
   CREATE DATABASE cloudex_test OWNER cloudex;
   ```

2. Create a virtual environment and install dependencies:

   ```bash
   python -m venv .venv
   # Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
   pip install -r requirements.txt
   ```

3. Copy `.env.example` to `.env`, set your database password, and generate `JWT_SECRET` and `PAYMENT_WEBHOOK_SECRET` (each at least 32 characters):

   ```bash
   python -c "import secrets; print(secrets.token_hex(32))"
   ```

4. Create the tables in both databases:

   ```bash
   alembic upgrade head
   alembic -x db=test upgrade head
   ```

5. Add sample data (safe to run more than once):

   ```bash
   python -m scripts.seed
   ```

   Sample logins, all with the password `Password123`:

   | Email | Role |
   |---|---|
   | `admin@example.com` | Admin |
   | `north@example.com`, `south@example.com` | Partners (10% and 7.25% commission) |
   | `ravi@example.com` (North), `meera@example.com` (South), `direct@example.com` (no partner) | Customers |

## Run

```bash
uvicorn app.main:app --reload
```

- Health check: http://127.0.0.1:8000/health
- API documentation (OpenAPI): http://127.0.0.1:8000/docs

With the server running, start the console client in a second terminal:

```bash
python -m console
```

Online payments go through a **simulated gateway**: `order pay` lets you choose whether the payment succeeds or fails. It signs its callback exactly as a real gateway would, and the callback goes through the same checks. It is off by default; `.env.example` switches it on for local use with `SIMULATED_GATEWAY_ENABLED=true`. Never switch it on in production: customers could mark their own orders paid.

## Test

```bash
pytest
```

- **Unit tests** cover the pure business rules and the console, and need no database.
- **Integration tests** run against `cloudex_test`. Each test runs in a transaction that is rolled back afterwards, and the test setup refuses any database whose name does not end in `_test`.
- **Concurrency tests** (`tests/integration/test_concurrency.py`) need real, separate connections. They commit their own data, use a far-future financial year so their numbers can't clash, and delete everything afterwards:
  - 50 invoices at the same moment get numbers 1 to 50, with no duplicates and no gaps
  - the same payment callback delivered 20 times at once gives one invoice and one commission entry
