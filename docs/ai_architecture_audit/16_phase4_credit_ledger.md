# Phase 4 — Copilot Credits ledger and reservations

## Scope

Phase 4 adds an isolated server-side accounting boundary. Copilot Credits are integer University
Copilot service units: non-transferable, non-cash, and unrelated to Neptun or Moodle identity. The
desktop can display a connected user's balance, but no existing Plan or lecture-note call consults,
reserves, or charges credits. There is no OpenAI key, AI execution, checkout, payment API, card data,
or bank credential in this phase.

## Ledger model

`CreditLedgerEntry` is append-only and contains a UUID, opaque user UUID, signed integer amount,
entry type, fixed `posted` status, user-scoped idempotency key and request fingerprint, optional job,
reservation and prior-entry links, bounded note/metadata, server timestamp, and actor label.

Supported entry types are:

- `PROMOTIONAL`: positive administrator grant.
- `MANUAL_PURCHASE`: positive record of an externally verified manual payment.
- `USAGE`: negative settled service charge.
- `REFUND`: positive compensating correction.
- `ADMIN_ADJUSTMENT`: signed correction with a required reason.
- `CHARGEBACK_REVERSAL`: negative compensating reversal with a required reason.

There is no mutable authoritative balance column. ORM mutation/delete guards, database constraints,
and the absence of mutation endpoints keep posted history immutable. Corrections are new compensating
entries.

## Balance and reservation semantics

Balances derive from database aggregates:

```text
posted   = SUM(posted ledger amounts)
reserved = SUM(non-expired active reservation amounts)
available = posted - reserved
```

Negative posted balances caused by correction or chargeback are exposed. Credit reservations are
separate records with positive integer amounts, active/settled/released/expired state, an
idempotency key, optional job and expiration, plus independent settlement/release keys and
timestamps. A reservation changes available balance only.

Settlement accepts an actual amount up to the reservation, atomically posts one negative `USAGE`
entry, marks the reservation settled, and releases the unused difference. A zero-cost settlement
closes the reservation without a zero-value ledger entry. Release closes an active reservation
without posting. Settled, released, and expired reservations cannot be acted on again except for an
exact idempotent replay.

## Idempotency and authorization

Every ledger mutation and reservation creation stores a user-scoped unique key plus a SHA-256
fingerprint of its business parameters. Same key and parameters return the prior object; conflicting
reuse raises an explicit conflict. Settlement and release use their own unique keys and fingerprints.

Only authenticated read endpoints are exposed to normal users:

- `GET /credits/balance`
- `GET /credits/ledger?offset=0&limit=100`
- `GET /credits/reservations?offset=0&limit=100`

Identity comes from the Phase 3 device token, and every query is scoped to that user. There are no
credit mutation endpoints. Pilot mutations are local administrator CLI operations, so the desktop
cannot credit, refund, adjust, charge, settle, or release anything.

## Manual pilot workflow

The tester pays outside the application. An administrator verifies that payment and executes
`add-credits --type manual_purchase` with a unique neutral reference. The immutable entry then
appears in balance and history reads. Payment method details and payment credentials are neither
needed nor accepted by the accounting model.

## Transaction and concurrency model

All financial services run in one database transaction. SQLite credit mutations begin with
`BEGIN IMMEDIATE`, taking the database write lock before reading balance or idempotency state. This
serializes local credit writers and prevents concurrent over-reservation, at the cost of unsuitable
multi-user write throughput. Tests exercise two concurrent reservations against one balance.

PostgreSQL uses `SELECT ... FOR UPDATE` on the owning user and reservation rows, so unrelated users
can proceed concurrently without changing the domain model. Unique constraints backstop ledger,
reservation, settlement, and release keys. Failed operations roll back ledger and reservation state
together.

## Migration decision

Alembic remains deferred for this local-only phase. SQLAlchemy `create_all` adds the two Phase 4
tables and indexes to an existing Phase 3 SQLite database without dropping Phase 3 users, invites,
devices, or jobs. The documented local reset command is available when disposable development data
can be discarded explicitly.

Before a hosted pilot, PostgreSQL and Alembic are mandatory. The first migration must baseline the
Phase 3 tables and create the credit ledger/reservation schema with its foreign keys, checks, unique
constraints, and indexes. Hosted deployments must never rely on `create_all` as schema migration.

## Desktop behavior

The optional Pilot backend dialog adds a read-only credits display and refresh action. Disconnected
startup still performs no backend request. Current Neptun, Moodle, Keepalive, Register, Academic,
Materials, Plan, ChatGPT, and lecture-note paths remain unchanged and ungated.

## Deferred

- Phase 5: backend OpenAI key, AI jobs, authoritative metering, and real job reservation/settlement.
- Phase 6: ChatGPT execution integration.
- Phase 7: hybrid routing and complete account/AI UX.
- Phase 8: hosted PostgreSQL/cloud and packaging validation.
- Phase 9: automated payment APIs, webhooks, invoicing, and chargeback automation.

