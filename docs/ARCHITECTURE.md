# Cloudex architecture

This document explains how Cloudex is built, how it keeps money and records correct, the trade-offs that were made, and the future enhancements.

## 1. The big picture

```mermaid
flowchart LR
    subgraph Client
        C[Console client<br/>python -m console]
    end
    subgraph Server["FastAPI application"]
        R[Routers<br/>app/api] --> S[Services<br/>app/services]
        S --> D[Domain rules<br/>app/domain]
        S --> P[Repositories<br/>app/repositories]
        S --> A[Adapters<br/>tokens, signing, clock]
    end
    G[Payment gateway<br/>simulated] -- signed callback --> R
    C -- HTTP + JSON, bearer token --> R
    P --> DB[(PostgreSQL)]
```

- **The console client** is a separate program. It only sends HTTP requests and prints the answers; it holds no business rules. A web or mobile front end could replace it without changing the server.
- **The server** is layered, and each layer has one job:

| Layer | Responsibility | Never does |
|---|---|---|
| `api/` routers | Parse the request, check the role, call a service, shape the response | Business decisions, SQL |
| `services/` | One use case each (place an order, mark it paid, ...). **Owns the transaction**: one commit per use case | HTTP details |
| `domain/` | Pure rules: the order state machine, commission arithmetic, invoice numbering format, financial years, report months | Any I/O, so it is unit-tested without a database |
| `repositories/` | All SQL, behind `typing.Protocol` interfaces | Decide anything |
| `adapters/` | Things that could be swapped: password hashing and tokens, the payment gateway, HMAC signing, the clock | |

Services depend on interfaces, not concrete classes (for example `PaymentGateway`, `Clock`, `OrderRepository`). Tests pass in fakes, such as a fixed clock to test "00:30 on 1 April".

## 2. Data model

```mermaid
erDiagram
    USERS ||--o| PARTNERS : "is a"
    USERS ||--o| CUSTOMERS : "is a"
    PARTNERS ||--o{ CUSTOMERS : "resells to"
    CUSTOMERS ||--o{ ORDERS : places
    PARTNERS ||--o{ ORDERS : "copied at order time"
    ORDERS ||--|{ ORDER_ITEMS : contains
    PRODUCTS ||--o{ ORDER_ITEMS : "copied into"
    ORDERS ||--o{ PAYMENT_EVENTS : receives
    ORDERS ||--o| INVOICES : "paid orders get"
    INVOICES ||--|{ INVOICE_ITEMS : contains
    INVOICES ||--o| COMMISSION_ENTRIES : "partner sales earn"
    PARTNERS ||--o{ COMMISSION_ENTRIES : earns
    USERS ||--o{ AUDIT_LOG : "acts in"
```

Plus `document_counters` (one row per document type and financial year) for invoice numbers.

Choices that shape the model:

- **UUID keys** for every record, so IDs can't be guessed and don't reveal how many records exist. People see readable numbers instead: `ORD/000123`, `INV/2627/000001`.
- **Money is `bigint` paise; rates are basis points.** No floats anywhere.
- **Snapshots**: order lines copy the product name and price; orders copy the customer's partner; invoices copy their lines, the billing name, email and address, and the partner's name; commission entries copy the rate. History never changes when current data does.
- **Archive, never delete** for products. Archived products can't be ordered but stay in old orders.
- **The database enforces the rules that must never break**: CHECK constraints (statuses, positive amounts, rates 0-100%, line total = price x quantity), UNIQUE constraints (one invoice per order, unique invoice numbers, unique gateway event IDs, one retry key per customer, unique active product names), and foreign keys.

## 3. Key flows

### Paying an online order

```mermaid
sequenceDiagram
    participant Cust as Customer (console)
    participant API as Cloudex API
    participant GW as Payment gateway
    participant DB as PostgreSQL

    Cust->>API: POST /api/orders (online)
    API->>GW: create payment
    GW-->>API: payment reference
    API->>DB: order PENDING_PAYMENT
    Note over Cust,GW: the customer pays at the gateway
    GW->>API: POST /api/payments/callback (signed)
    API->>API: verify HMAC signature
    API->>DB: lock the order row
    API->>DB: event seen before? then stop (duplicate)
    API->>DB: one transaction: event, PAID, invoice + lines, commission, audit
    API-->>GW: 200 PROCESSED / DUPLICATE / IGNORED
```

### Paying an offline order

The customer places the order as `PENDING_APPROVAL`. When the money arrives, the admin approves it, which runs exactly the same "mark paid" step (invoice, lines, commission, audit) in one transaction, with the admin recorded as the actor. If it never arrives, the admin rejects it with an optional reason.

## 4. How correctness is guaranteed

### Gap-free invoice numbers
Invoice numbers must be unique and have no gaps (a gap looks like a deleted invoice). A PostgreSQL sequence can't do this: a failed transaction loses its number. Instead, a `document_counters` row per document type and financial year is:

1. created on first use with `INSERT ... ON CONFLICT DO NOTHING`,
2. locked with `SELECT ... FOR UPDATE`, so concurrent invoices wait in line,
3. re-read after locking (`populate_existing`) and incremented **in the same transaction as the invoice**.

If the transaction fails, the increment is rolled back with it, so the number is reused. The lock is taken as late as possible to keep the wait short. **Test:** 50 simultaneous invoices get numbers 1 to 50.

### Duplicate-safe payment callback
Gateways may deliver the same event several times, even at once. The callback:

1. verifies the HMAC-SHA256 signature of the exact request bytes (constant-time comparison),
2. locks the order row,
3. only then checks whether the `event_id` was already processed: a simultaneous duplicate waited at step 2 and now sees the first one's result,
4. relies on a UNIQUE constraint on `event_id` as the last line of defence.

A paid order ignores further events. **Test:** the same event delivered 20 times at once gives one invoice and one commission entry.

### Commission ledger
Commission is written once, when the invoice is issued: `floor(total x rate / 10000)` using the partner's rate at that moment, and the rate is stored in the entry. Earnings are the sum of the entries. Changing a rate affects only future invoices.

### All or nothing
The status change, invoice, invoice lines, commission entry, payment event and audit entry are committed together or not at all. Services, not repositories, commit, so a use case can't be half-saved.

### Who sees what
Scope comes only from the login token. Queries for orders, invoices and customers always include the caller's scope (`WHERE customer_id = ...` or `WHERE partner_id = ...`), so a record outside it is simply not found: the answer is **404, not 403**, which doesn't reveal that it exists.

### Months and financial years in Indian time
Timestamps are stored in UTC. Report months and invoice financial years are computed in the business time zone (`Asia/Kolkata`, configurable) with half-open ranges (`start <= t < end`), so every moment belongs to exactly one month.

### Concurrent changes to one order
Cancelling, paying and approving all lock the order row first. If a customer cancels while the admin approves, one waits for the other and then gets a clear message.


## 5. Future enhancements

Features deliberately left out of the current version, in rough priority order:

1. **Refunds and credit notes**: a `PAID -> REFUNDED` transition, a credit note referring to the original invoice, a negative commission entry, revenue net of credit notes, partial refunds. The schema leaves room for this (the ledger and the document counters already support new document types).
2. **Several payment attempts per order**: keep the order open after a failed attempt, instead of failing it.
3. **Automatic expiry of unpaid orders** after a time limit.
4. **GST and seller details** on invoices.
5. **A real payment gateway** with the outbox pattern, so the gateway call happens outside the database transaction and nothing is lost if it fails.
6. **Account management**: editing names and addresses, password changes, moving a customer to another partner (past commission stays with the original partner).
7. **Reporting at scale**: indexes checked with `EXPLAIN ANALYZE`, a monthly summary table, caching.
8. **Async database access** and horizontal scaling (stateless JWTs already allow several API servers).
9. **A web interface** using the same API.
