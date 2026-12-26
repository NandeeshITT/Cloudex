# Cloudex

A billing and reseller commerce backend with a console client.

An admin sells fixed-price products directly to customers or through partners (resellers). Customers pay online (simulated gateway) or offline (admin approval). Paid orders receive an immutable, gap-free numbered invoice, and partners earn commission recorded in a ledger. Each role sees only its own data.

> Status: in development.

## Tech stack

- Python 3.14, FastAPI, Pydantic
- PostgreSQL, SQLAlchemy (sync), Alembic
- pytest

## Project layout

```
app/
  api/           HTTP routers (no business logic)
  schemas/       request/response models and validation
  services/      use cases, transaction boundaries
  domain/        pure business rules, no I/O
  repositories/  database access behind interfaces
  adapters/      payment gateway, clock
  db/            SQLAlchemy models and session
console/         console client (talks to the API over HTTP)
migrations/      Alembic migrations
scripts/         sample data
tests/
  unit/          pure logic, no database
  integration/   API and real PostgreSQL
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

   Sample logins, all with the password `Password123`: `admin@example.com`, `north@example.com` (partner), `ravi@example.com` (customer).

## Run

```bash
uvicorn app.main:app --reload
```

- Health check: http://127.0.0.1:8000/health
- API docs: http://127.0.0.1:8000/docs

With the server running, start the console client in a second terminal:

```bash
python -m console
```

Type `help` for the commands, for example `login admin@example.com`, then `products`.

## Test

```bash
pytest
```
