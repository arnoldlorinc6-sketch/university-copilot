# Phase 8A.3: real Railway PostgreSQL acceptance

Execution date: 2026-11-08. Database acceptance only; no hosted FastAPI deployment.

## Connection and isolation evidence

Windows listener inspection verified `127.0.0.1:15432`. Read-only psycopg 3
queries through that tunnel reached PostgreSQL **18.6 (Debian
18.6-1.pgdg13+2)**, database `railway`, role `postgres`, service port 5432.
The default database initially had zero user relations, but was **not** designated
disposable and was never migrated or populated. The role had CREATE DATABASE
permission, so acceptance used fresh databases rather than a shared schema.

Credentials were read privately from the existing Railway CLI's service variables,
captured in memory, URL-encoded using SQLAlchemy `URL.create`, and passed only in
the test child environment. No DSN/password was put in command-line arguments,
tracked files, dotenv files, or evidence reports. The test runner removes inherited
OpenAI/backend settings before starting pytest. Test apps use synthetic keys,
fake providers, and explicit database settings; real provider construction/HTTP is
forbidden by acceptance fixtures.

Each run requires `--run`, an explicit Railway project, and the existing loopback
tunnel. Before CREATE DATABASE, the runner checks source identity/permissions,
validates the exact random target name, and proves that name does not exist.
It creates from `template0`, then checks actual dialect, `current_database()`,
`current_schema()`, effective search path, and absence of user relations/custom
schemas before any migrations. Tests separately enforce both opt-ins and the
exact expected database name. No SQLite fallback exists.

Cleanup checks the created database's exact name, OID and ownership. It drops only
that database without FORCE or terminating sessions. It never deletes the Railway
service/project, closes the user's tunnel, or writes application tables in `railway`.

## Tests and observed results

The original **seven previously skipped tests actually executed and passed**, with
zero skips or failures, on isolated database
`uc_8a2_test_8a3_20261108_c645151667f5`. Runtime: 90.93 seconds.

They verify:

- Empty database -> eight-table `8a1_initial` baseline -> additive `8a2_recovery`
  head; earlier-revision synthetic record preserved; re-upgrade is safe; metadata
  matches ORM declarations and current revision is correct.
- Foreign keys, indexes, UUID text round trip, UTC-aware timestamps, and integer
  overflow rolling back without corrupting the credit balance.
- Independent spawned processes each reserving 80 credits from a 100-credit user:
  exactly one succeeds, one is insufficient, and available balance is 20.
- A cold concurrent same-key transcription race invokes a fake provider once,
  yields one job, and settles one usage debit.
- Concurrent settlement returns the same debit identity exactly once.
- Pool dispose/reconnect retains committed data.
- PostgreSQL triggers reject direct UPDATE/DELETE of resolution audit records.

An expanded run adds PostgreSQL process-death/restart tests at reserved, dispatched
and measured boundaries; repeat-key retry without redispatch; expired uncertain
holds; durable idempotent manual release/settlement; late-worker fencing; statement
timeout rollback; JSON round trip; and check-constraint reflection.
The expanded run **actually executed 13 tests: 13 passed, 0 failed, 0 skipped**
in 241.09 seconds on isolated database
`uc_8a2_test_8a3_20261108_00853ea493b4`. This includes the original seven again,
plus six added cases. The created database was dropped after the run.

The crash tests use a real child process exiting via `os._exit(78)` and a new
engine/application factory for recovery. A same-key request never calls the fake
provider again. Unstarted jobs release safely; dispatched uncertain jobs retain
their hold past expiry; saved metering settles once even when the functional result
was lost. Both evidence-backed release and settlement survive reconnect/replay with
one audit record and fence a late worker. A real PostgreSQL statement timeout rolls
back a reservation; subsequent work and nested JSON/null values round-trip safely.

Final offline regressions, executed separately:

- `pytest ... tests lecture_note_pipeline/tests --ignore=tests/test_backend_phase8a2_postgres.py`:
  **415 passed, 14 subtests passed**, 186.86 seconds; two existing
  Starlette/httpx/anyio deprecation warnings. The PostgreSQL module was deliberately
  excluded from this offline command because its 13 cases ran separately against
  the real isolated database; these are not silently skipped acceptance tests.
- Phase 8A.1 preparation + Phase 8A.2 recovery subset: **63 passed**.
- Offline isolation guards: **16 passed** (also included in the 415 total).
- Materials: **83 run, 82 passed, 1 existing skip**; Materials disambiguation:
  **39 passed**; Materials lecture notes: **19 passed**; Plan: **37 passed**;
  optional AI Phase 1: **9 passed**; capability Phase 2: **19 passed**.

No credentials or real pilot credits were used by any fake-provider test. The
database connection itself used the Railway database credentials privately.

An initial attempt stopped with seven setup errors because Windows denied access
to an existing shared pytest temp directory. No migration/test body executed in
that attempt. The runner now uses a fresh per-run pytest temp directory and disables
the shared pytest cache. Its isolated database
`uc_8a2_test_8a3_20261108_40509687d63b` was removed safely.

Non-secret exact pytest output and cleanup summaries are preserved locally under
`.staging/phase8a3/<database-name>/{pytest.txt,summary.json}`. This directory is
ignored by Git; it contains no credential configuration. Do not infer PostgreSQL
success from the independent offline suite.

## Safe rerun

Keep the existing SSH tunnel open. Use the existing authenticated Railway CLI;
do not paste database passwords or export a DSN into terminal history. From the
repository root, with the virtual environment active:

```powershell
python -B backend_phase8a3_railway_postgres_check.py --run --project <RAILWAY_PROJECT_ID> --port 15432 --service Postgres --environment production --railway-cli "$env:APPDATA\npm\node_modules\@railway\cli\bin\railway.exe"
```

Use the actual listener port if different. `--railway-cli` may be omitted when a
working native Railway executable is on PATH. The executable performs only service
variable reads; it does not deploy or alter Railway configuration. This runner
requires permission to create/drop its own database. If credentials, tunnel,
permission, emptiness or identity checks fail, investigate rather than bypassing
the guard or using the default database. A cleanup failure leaves the named test
database for inspection; never delete another database to compensate.

The lower-level Phase 8A.2 runner still exists, but now additionally requires
`UNIVERSITY_COPILOT_POSTGRES_EXPECTED_DATABASE` to match the exact database name,
alongside `UNIVERSITY_COPILOT_RUN_POSTGRES_ACCEPTANCE=1`,
`UNIVERSITY_COPILOT_POSTGRES_DISPOSABLE_CONFIRMED=1`, and the privately injected
`UNIVERSITY_COPILOT_POSTGRES_TEST_URL`. It does not create or delete databases.
Prefer the Railway wrapper, which handles these values only in a child process.

Offline validation remains separate:

```powershell
python -B -m pytest -q tests lecture_note_pipeline/tests --ignore=tests/test_backend_phase8a2_postgres.py
```

## Scope of changes and remaining deployment gates

This phase adds `backend/postgres_acceptance.py`, the Railway acceptance runner,
and offline safety tests; strengthens the existing PostgreSQL fixture/runner;
extends the real PostgreSQL suite; and updates this audit and backend runbook.
No business-code or migration revision defect was demonstrated by the 13
PostgreSQL tests. Changes address test isolation and acceptance coverage.

These results establish database migration, concurrency and recovery behavior on
the tested PostgreSQL instance. They do not establish hosted-service readiness.
Remaining gates include public HTTPS/proxy policy, database TLS and least-privilege
roles (acceptance used the administrative `postgres` role), connection/pool budgets,
host/proxy body and timeout limits, hard-crash audio cleanup/retention scheduling,
backups and restore, and an actual PostgreSQL **server** restart. Killing synthetic
client processes or disposing a connection pool is not a server-restart test.
The provider-success/receipt-commit gap remains conservatively uncertain.

No hosted backend, desktop URL cutover, real pilot identities/credits, university
sessions, local SQLite migration, OpenAI request, commit, or push is part of this
task. Existing local pilot/backend/desktop configuration is retained.

All three databases created by this task (the initial temp-directory failure,
seven-case run and thirteen-case run) were dropped using exact-name/OID/owner
checks. Non-secret pytest logs, cleanup summaries and synthetic local test fixtures
remain under ignored `.staging/phase8a3/`; no database password or DSN is stored
there. The existing Railway PostgreSQL service/project and SSH tunnel remain.
Final read-only verification found **zero remaining task-created databases** and
**zero user relations in the default `railway` database**; the listener remained
on `127.0.0.1:15432`. Evidence: `.staging/phase8a3/final-cleanup.json`.

**Phase 8A.3 database acceptance passed for the tested scope. Hosted deployment
remains blocked on the operational gates above and separate authorization.**
