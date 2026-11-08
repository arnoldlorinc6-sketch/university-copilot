# Phase 8A.1: backend deployment preparation (not deployed)

## Audit and implementation plan — recorded before implementation

Inspected `backend/app/{main,config,db,models,auth,services,credits,transcriptions,
reasoning,reasoning_config,reasoning_http,transcription_provider,reasoning_provider}.py`,
routes, admin CLI, backend dependency/env files, README and existing offline tests.
No local pilot database was opened or migrated. No desktop settings were changed.

Actual findings:

- FastAPI factory and admin CLI unconditionally call `initialize_schema()` /
  `Base.metadata.create_all()`. No Alembic infrastructure or PostgreSQL driver exists.
  Config reads process environment only; Uvicorn explicitly loads `backend/.env`.
  There is no lifespan-managed worker, startup reconciliation or shutdown recovery.
- Eight tables: users, invites, device_sessions, jobs, credit_reservations,
  credit_ledger_entries, transcription_job_details and reasoning_job_details.
  UUIDs are text; JSON is generic SQLAlchemy JSON; timestamps request timezone support;
  credits are integers. Unique keys protect opaque-token hashes and user-scoped
  operation/idempotency keys. Three named check constraints cover reservation positivity
  and posted/nonzero ledger entries. Ledger immutability is ORM-event enforcement,
  not a database trigger. JSON null is already handled explicitly in reasoning purge.
- SQLite writers use `BEGIN IMMEDIATE`; non-SQLite writers use `SELECT FOR UPDATE`
  on the owning user. Settlement/release also lock the reservation. Reservation,
  ledger debit and completion are transactional; provider execution occurs between
  transactions. This is promising PostgreSQL support, not a tested concurrency claim.
- Auth uses hashed opaque secrets (no separate JWT signing secret). Invitation
  consumption uses a conditional UPDATE. The API dependency updates device last-seen
  and commits after the route. No browser CORS middleware exists or is required by
  the native desktop; do not add credentialed wildcard CORS.
- Both AI routes are synchronous request-bound operations, not queued workers.
  Provider timeouts default to 120 seconds with SDK retries disabled. Reasoning
  catches database uniqueness races; transcription catches reservation-key conflicts
  but does not generally catch IntegrityError. PostgreSQL READ COMMITTED behavior
  and same-key races need live disposable-Postgres testing before provisioning.
- Transcription copies audio into OS temp with a 12 MiB application limit and
  finally-unlink; multipart parsing/spooling happens before that check. SIGKILL
  bypasses cleanup. Mutagen/wave inspect media, ffprobe is a fallback with a Windows
  discovery branch; a future Linux image must supply ffprobe for unsupported media.
- Results/usage/pricing live in the SQL database. Reasoning results expire lazily
  or by an explicit CLI purge (default 24h); transcription results have no retention
  purge. Inputs/images/prompts are not persisted as recoverable execution inputs.
- A crash after reservation/provider execution can leave running/uncertain jobs.
  Reservations expire after two hours and expired holds no longer reduce available
  balance, even if provider outcome is unknown. No automatic safe reconciliation
  exists. Reusing a job key returns its stored state; it does not resume work.
- Desktop already permits HTTP only on loopback and requires HTTPS remotely.
  No desktop URL/token or local-versus-remote selector change is needed here.

Implementation plan:

1. Keep development defaults and SQLite create-all; add opt-in production validation
   with PostgreSQL-only URL normalization, explicit HTTPS public origin, backend key,
   configured transcription/reasoning prices, bounded settings and ephemeral temp path.
2. Add psycopg 3 binary driver and Alembic. Freeze the complete current schema as a
   baseline for new empty databases. Migration commands require an explicit URL and
   never fall back to the local pilot DB; production startup/admin only verify schema.
3. Preserve financial and job execution code. Test schema/URL/config/startup boundaries
   using disposable SQLite, generate PostgreSQL SQL offline and compare metadata.
4. Document PostgreSQL concurrency and hosted job-durability acceptance gates.
   Do not force a new worker architecture into this preparation phase.

**Deployment remains blocked** pending representative PostgreSQL execution/concurrency
and restart/reconciliation testing. These blockers do not prevent isolated config,
driver and migration preparation. No cloud provisioning or production cutover is authorized.

## Implemented boundary

Development remains the default. The exact existing command remains supported:

```powershell
python -m uvicorn backend.app.main:create_app --factory --env-file backend/.env --host 127.0.0.1 --port 8000
```

The factory still bootstraps SQLite development tables; it never discovers another
dotenv file. `UNIVERSITY_COPILOT_BACKEND_ENV=production` opts into strict validation
and read-only migration-head/table verification in both server and admin entrypoints.
The destructive development reset command is forbidden in production. Existing
backend version/capability contracts and all desktop code remain unchanged.

Production requires a PostgreSQL URL with credentials, a public HTTPS origin, the
backend provider key, finite positive device lifetime, approved nonzero transcription
pricing/version, valid per-model reasoning prices/version for all effective stages,
positive finite limits, and an absolute writable ephemeral directory. Malformed
production env values raise sanitized errors without rejected values; key and DB
URL are excluded from settings repr. No signing secret was invented: device auth
already uses random opaque secrets and stored hashes. This validation cannot prove
the supplied key works or the provider supports a model.

`UNIVERSITY_COPILOT_DATABASE_URL` remains canonical. Production alone may fall back
to `DATABASE_URL`; development ignores it. `postgres://` and `postgresql://` normalize
to `postgresql+psycopg://`, with synchronous psycopg 3, pool pre-ping and explicit
READ COMMITTED. Other PostgreSQL drivers are not silently selected. Alembic and
psycopg binary dependencies are in the backend manifest, which dev requirements
already include. Verified installed versions: Alembic 1.20.1, psycopg/psycopg-binary
3.3.8, SQLAlchemy 2.1.6; supported ranges remain in requirements-backend.txt.

No CORS middleware was added. The native desktop already rejects remote plain
HTTP. Public URL validation is not Host-header enforcement or proxy-trust
configuration. HTTPS termination, database TLS/certificates, ingress policy and
forwarded headers remain future acceptance work. A future one-instance/one-worker
Linux process should use Railway's injected `PORT`, bind `0.0.0.0` and run the same
factory. Its conceptual start command and all environment variables are in the
[backend runbook](../../backend/README.md#phase-8a1-future-postgresql-hosting-preparation--not-deployed).
No Railway config/project/resource or remote secrets were created.

Only production transcription audio copies use the configured ephemeral directory;
development continues to use OS temp. `TMPDIR`/multipart spooling and an ephemeral
directory should be prepared before a future Linux process starts. No durable
filesystem volume is required for the SQL data model; managed PostgreSQL owns
identities, financial state, jobs, usage and retained results. Raw uploads are
not durable recovery inputs.

## Migration baseline and verification

`8a1_initial` freezes all eight current tables, current column types/nullability,
indexes, primary/foreign keys, uniqueness and the three check constraints. There
are no data imports or seed credits. The revision contains explicit Alembic
operations and never imports evolving ORM metadata to create tables.

Migration CLI commands require the separate explicit
`UNIVERSITY_COPILOT_MIGRATION_DATABASE_URL`; they never load `.env` or fall back to
the pilot URL. Offline PostgreSQL SQL generation does not connect. SQLite migrations
additionally require `UNIVERSITY_COPILOT_ALLOW_DISPOSABLE_SQLITE_MIGRATION=1` and
still refuse an existing unversioned schema. Tests use pytest temporary paths only.

An initial upgrade/downgrade/re-upgrade ran on disposable SQLite. Alembic metadata
comparison reports no differences, and independent reflection checks column and
named-check coverage. Generated PostgreSQL SQL covers every table, generic JSON,
timezone-aware timestamps, indexes and constraints. Existing unversioned SQLite
fixture files were refused without byte changes. Production-policy tests use
injected disposable SQLite engines to prove no startup/admin DDL; these are **not**
PostgreSQL startup tests.

No PostgreSQL server, psql, postgres or Docker executable was available in this
environment. **No PostgreSQL upgrade, downgrade, query round trip, financial
concurrency test or actual PostgreSQL production startup has been executed.**
Offline SQL compilation and driver import cannot establish those properties.

Existing pilot SQLite is intentionally not stamped or migrated. Any future
baseline adoption needs a separately authorized backup, exact schema/data review
and operator plan; no automatic `stamp head` is provided. A new empty remote
database receives no local records/tokens/balances. See the runbook for safe offline
commands and later empty-target-only upgrade/current/check commands.

## Financial concurrency assessment

The existing payment primitives are unchanged. SQLite retains BEGIN IMMEDIATE.
PostgreSQL queries lock owning users; settlement/release first lock their reservation,
then the owning user. Balance aggregates run after the owning-user lock. Under
READ COMMITTED, a waiting writer should observe committed changes before approving
another reservation. Settlement amount cannot exceed the hold; ledger debit and
reservation transition commit together. User-scoped unique operation keys protect
repeat charging, with request fingerprints detecting conflicting replay.

However, database execution/lock ordering/deadlock rollback must be proven on real
PostgreSQL, including top-up vs reservation, two concurrent reservations near the
balance limit, concurrent settlement/release and duplicate job submission. One
instance still has multiple request threads. Review transaction/lock order before
any financial extension. No new broad retry policy is introduced here.

In particular:

- Reasoning handles a uniqueness race and replays its saved detail. Transcription
  mainly maps reservation-key conflicts to HTTP 409; actual PostgreSQL duplicate
  races and failure paths need acceptance tests, never automatic provider retries.
- Credits and some usage fields are PostgreSQL signed 32-bit INTEGER, while SQLite
  accepts a wider integer range. Approved pilot prices/grants/reservations must fit
  those bounds. Decide explicit bounds or a reviewed BigInteger revision before
  permitting unbounded administrative amounts; overflow must roll back before work.
- Timezone columns compile to TIMESTAMP WITH TIME ZONE; existing naive-SQLite UTC
  adapters remain. JSON null semantics are already considered by reasoning purge,
  but JSON/timezone/constraint behavior still needs a real PostgreSQL round trip.
- Ledger immutability is ORM-only. Production database roles and operational access
  must prevent accidental direct financial edits; database-level protections are a
  separate hardening decision, not a claim made by this baseline.
- Auth's request-scoped identity transaction/connection remains open through the
  synchronous route, even though financial locks are committed before provider I/O.
  Review idle transaction limits and the default pool budget (5 plus 10 overflow)
  under representative concurrent requests. Do not add a pooler by assumption.

## Job, restart, timeout and retention gates

No durable job worker architecture has been added or certified. Current execution:
validate/upload -> commit hold and running job -> provider call -> commit settlement
and result -> return. SDK retries are disabled. Network/unknown outcomes preserve
uncertain holds rather than deliberately retrying paid work; restart does not resume.

Required before accepting remote paid jobs:

1. Design/test reconciliation for crashes before provider, during provider, and
   after provider success but before settlement/result commit. Do not automatically
   replay a paid call or free an uncertain hold. Account for current automatic hold
   expiry (default 2h) making funds available despite unresolved provider outcome.
2. Prove in-progress idempotency across requests, shutdown and process restart.
   With no persisted input, current running jobs cannot simply be picked up elsewhere.
   Decide a bounded synchronous pilot policy or a durable dispatch design explicitly.
3. Verify actual hosting/proxy upload/response timeouts and shutdown grace against
   provider timeouts. Enforce ingress/body limits before multipart spooling, not
   just our second-copy 12 MiB bound; test slow/large uploads without private audio.
4. Define crash-safe temp sweeps, media dependencies, result retention and purge
   schedule. Normal exception cleanup is tested; SIGKILL cleanup is not guaranteed.
   Reasoning purge is CLI/lazy, not a scheduler. Transcripts have no purge policy yet.
5. Treat `/health` as process/configuration liveness. It does not call providers or
   revalidate database availability after startup, check balances or reconcile jobs.

## Files changed

- `.gitignore`, `requirements-backend.txt`: permit only the production example and
  formally declare Alembic/psycopg dependencies. Existing dev manifest includes them.
- `backend/app/config.py`, `deployment.py`: opt-in hosted contract and safe validation.
- `backend/app/db.py`, `main.py`, `backend/admin.py`: URL/driver/isolation foundations,
  development bootstrap versus read-only production schema policy and reset guard.
- `backend/app/transcriptions.py`: production-only configurable audio-copy directory.
- `backend/app/migrations.py`, `backend/alembic.ini`, `backend/migrations/env.py`,
  `script.py.mako`, `versions/8a1_initial.py`: explicit migration infrastructure/baseline.
- `backend/.env.production.example`, `backend/README.md`, this audit: placeholders,
  unchanged local command, migration safety, operating contract and acceptance gates.
- `tests/test_backend_phase8a1_preparation.py`, `tests/test_runtime_baseline.py`:
  production/dev/migration/financial boundary and formal dependency checks.

## Verification results

- Full `python -B -m pytest -q tests lecture_note_pipeline/tests`: **372 passed**,
  **14 subtests passed**, two existing Starlette/httpx/anyio deprecation warnings.
  Includes Phase 3 identity, Phase 4 ledger/concurrency, 5A transcription, 5B reasoning,
  Phase 6 provider, Phase 7 routing/settings and Skip-all regressions.
- Phase 8A.1 targeted suite: **38 passed**, including env/secret-safe traceback checks,
  PostgreSQL driver import without connecting, migration coverage/round-trip,
  production read-only startup/admin policy and the unchanged Uvicorn startup shape
  with a disposable env/database fixture. No listener occupied the user's port 8000.
- Materials: **83 run, 82 passed, 1 existing skip**; disambiguation **39 passed**;
  Materials lecture notes **19 passed**; Plan **37 passed**. All use offline fakes.
- Two additional dependency manifest/import/version cases were added after the full
  run; the final runtime-baseline subset passed **12 tests** separately.

Only mocked providers and disposable databases were used. The dependency install
downloaded Python packages; no cloud service, account operation or paid API request
was made. Existing local env/database/credential files and desktop URL/token were
not changed; no migrations, schema commands, admin balance operations or reset
were run against the pilot database. No commit, tag, push or release was made.

## Sharply scoped Phase 8A.2 recommendation

First run a **disposable PostgreSQL acceptance gate**, not a desktop cutover: apply
the empty baseline, check metadata/timezones/JSON/constraints and prove the financial
races/rollback behavior above. Resolve the uncertain-job/expiry and timeout/restart
policy before enabling remote paid execution. Then obtain separate authorization
for an isolated one-instance Railway acceptance service and its resource budget;
verify TLS, health/readiness, upload limits, recovery, retention and backup restore
with new synthetic identities and deliberate fresh grants. Remote acceptance must
pass before a separately approved single desktop URL/re-pairing cutover. Keep the
current local backend and pilot data intact; no automatic data transfer or permanent
local/remote switching UX is included.
