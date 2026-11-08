# University Copilot backend — deployment preparation and recovery (Phase 8A.2)

This service provides a separate University Copilot pilot identity, connection jobs, an append-only
Copilot Credits ledger, and backend-owned lecture transcription. It never receives university
credentials or sessions. Transcription audio is temporary and is deleted after each provider call.

## Install and start locally

From the repository root:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-backend.txt
# First setup only: copy the template if backend/.env does not already exist.
if (-not (Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
# Edit backend/.env locally and supply your real API key; do not paste it into logs.
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:create_app --factory --env-file backend/.env --host 127.0.0.1 --port 8000
```

`BackendSettings.from_env()` reads process environment variables only. It does not
automatically discover the desktop's project `.env`. Uvicorn's explicit `--env-file`
loads the chosen file before creating the app. For the existing local development
setup, `--env-file .env` can instead reuse the working project configuration; keep
hosted backend configuration separate from university/desktop credentials.
Existing shell variables take precedence over the file. If a stale shell key is
set, stop Uvicorn and run `Remove-Item Env:OPENAI_API_KEY -ErrorAction SilentlyContinue`
before restarting with the intended file. Restart after changing configuration;
an already-running backend retains its startup settings. Never use a placeholder
such as `backend-only-secret` as the actual key.

The default development database is `backend/university_copilot_dev.db`. Schema tables are
created explicitly when the application factory starts. Override it without editing source:

```powershell
$env:UNIVERSITY_COPILOT_DATABASE_URL = 'sqlite:///./backend/my_dev.db'
```

Use the same database URL and repository working directory for the server and
admin commands. Admin commands read the shell environment, not Uvicorn's env file;
export a custom database URL in the admin window too. A normal restart preserves
users, device registrations, credits, jobs, and idempotency records in the file-backed
database. A different URL, working directory, or explicit database reset does not.

The desktop defaults to `http://127.0.0.1:8000`. A future HTTPS pilot URL is configured with:

```powershell
$env:UNIVERSITY_COPILOT_BACKEND_URL = 'https://copilot.example.edu'
```

## Pilot administration

Create a user, then create a single-use invite. The invite is shown once and only its SHA-256
representation is retained by the service.

```powershell
python -m backend.admin create-user --name "Pilot A"
python -m backend.admin create-invite --user USER_UUID --hours 24
python -m backend.admin list-users
python -m backend.admin list-invites --user USER_UUID
python -m backend.admin revoke-invite --invite INVITE_UUID
python -m backend.admin list-devices --user USER_UUID
python -m backend.admin revoke-device --device DEVICE_UUID
python -m backend.admin disable-user --user USER_UUID
```

## Copilot Credits administration

Credits are integer University Copilot service units. The posted balance is the sum of immutable
ledger entries; active reservations reduce only the available balance. References are idempotency
keys and must identify one financial operation consistently.

```powershell
python -m backend.admin add-credits --user USER_UUID --amount 1000 --type promotional --reference PROMO-001
python -m backend.admin add-credits --user USER_UUID --amount 2000 --type manual_purchase --reference PILOT-2026-0001
python -m backend.admin adjust-credits --user USER_UUID --amount -50 --reason "Correction" --reference ADJUST-001
python -m backend.admin refund-credits --user USER_UUID --amount 50 --reason "Correction" --reference REFUND-001 --related-entry ENTRY_UUID
python -m backend.admin chargeback-credits --user USER_UUID --amount 2000 --reason "Verified chargeback" --reference CHARGEBACK-001 --related-entry ENTRY_UUID
python -m backend.admin credit-balance --user USER_UUID
python -m backend.admin credit-history --user USER_UUID
```

The manual-purchase command records a payment that the administrator has already verified outside
the application. Notes and references must remain neutral and must never contain card, bank-login,
or other payment credentials.

Transcription automatically reserves and settles credits. The following manual
primitives are for administration/testing; do not manually settle a running job:

```powershell
python -m backend.admin reserve-credits --user USER_UUID --amount 200 --reference job:JOB_UUID:reserve
python -m backend.admin credit-reservations --user USER_UUID
python -m backend.admin settle-reservation --reservation RESERVATION_UUID --amount 137 --reference job:JOB_UUID:settle
python -m backend.admin release-reservation --reservation RESERVATION_UUID --reference job:JOB_UUID:release
```

Settlement posts one negative `USAGE` entry for the actual amount and closes the reservation. Any
unused reserved amount becomes available automatically. Repeating the same operation with the same
parameters returns the existing result; reusing its reference with different parameters is rejected.

Open **Pilot backend** in the desktop header, enter the invite and activate the device. The
returned opaque device credential is stored under the separate Windows Credential Manager target
`UniversityCopilot/Backend/DeviceToken`. Use **Test identity** and **Run connection test job** to
complete the local flow. Disconnecting removes the local credential; administrative revocation
invalidates it server-side.

Health can be checked without credentials:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

Run the offline boundary check:

```powershell
python backend_phase3_check.py
python backend_phase4_credit_check.py
python backend_phase5a_transcription_check.py
python backend_phase5b_reasoning_check.py
```

## Backend transcription

Transcription remains disabled until the backend has an API key and explicit integer credit
pricing:

```powershell
# The backend-only API key is supplied through backend/.env or its process environment.
$env:UNIVERSITY_COPILOT_TRANSCRIPTION_CREDITS_PER_MINUTE = '10'
$env:UNIVERSITY_COPILOT_TRANSCRIPTION_PRICING_VERSION = 'pilot-v1'
```

In the separate desktop shell, select the backend adapter:

```powershell
$env:UNIVERSITY_COPILOT_BACKEND_TRANSCRIPTION_ENABLED = '1'
```

The API key, rate, and pricing version belong to the backend process. The adapter
switch belongs to the desktop process; it does not expose the backend API key. Optional controls include
`UNIVERSITY_COPILOT_TRANSCRIPTION_MODEL`, `UNIVERSITY_COPILOT_TRANSCRIPTION_MAX_UPLOAD_BYTES`,
`UNIVERSITY_COPILOT_TRANSCRIPTION_RESERVATION_BUFFER_BPS`, and
`UNIVERSITY_COPILOT_BACKEND_FFPROBE`. Consumer pricing defaults to zero so an accidental startup
cannot create unmetered provider work.

The desktop-direct path remains available by default in local development with an
existing API key in the environment or project `.env`, preserving the Materials
workflow while backend transcription is being tested. It can be explicitly enabled:

```powershell
$env:UNIVERSITY_COPILOT_BUILD_MODE = 'development'
$env:UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION = '1'
```

Set `UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION=0` to disable it locally.
Pilot or production build modes always reject that direct path. Explicit backend
selection takes priority and never falls back to the desktop API on failure.

The optional `backend_phase5a_live_smoke.py` makes a real provider request and therefore incurs API
cost. It refuses to run without `UNIVERSITY_COPILOT_RUN_LIVE_TRANSCRIPTION=1` and
`UNIVERSITY_COPILOT_LIVE_AUDIO_FIXTURE`. Keep `OPENAI_API_KEY`, device tokens, and fixture content
out of the repository and command output.

See [the reproducible Phase 5A checkpoint](../docs/PHASE5A_BASELINE.md) for exact
smoke-test commands, reservation expectations, replay behavior, and offline checks.

## Backend structured reasoning (Phase 5B)

Text and visual reasoning are disabled until the backend key, per-model prices,
and pricing version are configured. The env template has commented development
examples, not final retail prices:

```powershell
$env:UNIVERSITY_COPILOT_REASONING_TEXT_MODEL = 'gpt-5.6-sol'
$env:UNIVERSITY_COPILOT_REASONING_VISUAL_MODEL = 'gpt-5.6-sol'
$env:UNIVERSITY_COPILOT_REASONING_PRICING_VERSION = 'phase5b-dev-v1'
$env:UNIVERSITY_COPILOT_REASONING_PRICING_JSON = '{"gpt-5.6-sol":{"input_credits_per_million":100,"cached_input_credits_per_million":10,"output_credits_per_million":200}}'
```

Rates are integer Copilot Credits per million tokens. Every effective model needs
a price entry. Restart Uvicorn after changing its environment. `/health` exposes
configuration-only capability flags. Authenticated `/reasoning/text` and
`/reasoning/visual` accept only registered lecture tasks; reasoning job retrieval
is owner-only. Pillow validates bounded PNG/JPEG images in memory, without temp files.

Reasoning reserves the configured input/output ceiling before execution and settles
measured usage. Malformed billable output still settles valid usage. Unknown outcomes
or usage beyond the reservation require reconciliation, not blind retry. Reasoning
tokens are part of output tokens and never counted twice.

Results expire after 24 hours by default. Schedule
`python -m backend.admin purge-reasoning-results` to remove expired idle results.
Inputs, images, and prompts are not persisted. Existing ChatGPT/Plan/lecture routes
do not switch automatically. Optional **paid** text smoke check in the desktop shell:

```powershell
$env:UNIVERSITY_COPILOT_BUILD_MODE = 'development'
$env:UNIVERSITY_COPILOT_BACKEND_REASONING_ENABLED = '1'
$env:UNIVERSITY_COPILOT_RUN_LIVE_REASONING = '1'
python backend_phase5b_live_smoke.py
```

For visual checking add `UNIVERSITY_COPILOT_LIVE_REASONING_VISUAL=1` and
`UNIVERSITY_COPILOT_LIVE_REASONING_IMAGE=C:\path\to\tiny-slide.png`. Keep secrets
and private content out of source control and logs. See the [Phase 5B operating guide](../docs/ai_architecture_audit/18_phase5b_backend_reasoning.md)
for all limits, stage mapping, failure semantics, Plan's deferred seam, direct API
development compatibility, retention, tests, and replay checks.

## Safe development reset

Stop the backend first, then explicitly confirm a file-backed SQLite reset:

```powershell
python -m backend.admin reset-dev-db --yes
```

The command refuses non-SQLite URLs and in-memory databases. It does not touch desktop state.

## Database evolution and deployment boundary

Plain HTTP is only acceptable on loopback during development. A hosted pilot must use HTTPS and
should use PostgreSQL via `UNIVERSITY_COPILOT_DATABASE_URL`. A frozen Alembic baseline now exists
for a **new, empty** database. Development retains its legacy `create_all` bootstrap;
production startup and admin commands only verify the migration head and required tables.
No migration runs at application startup. Existing unversioned SQLite databases remain on
the development path; no automatic baseline stamping or conversion is performed.

SQLite credit writers use `BEGIN IMMEDIATE`, serializing all write transactions to prevent two
reservations from overspending. PostgreSQL uses owning-user row locks and permits unrelated users to
proceed concurrently. PostgreSQL remains the required hosted target.
No Neptun or Moodle identity, password, TOTP value, cookie, browser profile, university token,
download, or browser/session state belongs in this database.

## Phase 8A.1: future PostgreSQL hosting preparation — NOT DEPLOYED

The current desktop URL/token, local database and `backend/.env` remain unchanged.
The existing local command is still:

```powershell
python -m uvicorn backend.app.main:create_app --factory --env-file backend/.env --host 127.0.0.1 --port 8000
```

The default `UNIVERSITY_COPILOT_BACKEND_ENV=development` ignores Railway's generic
`DATABASE_URL` and retains the current SQLite URL. Do not set production mode in
the local development shell or load a production example implicitly.

### Future production environment contract

See [.env.production.example](.env.production.example) for placeholders.
It is not a deployable file until separately reviewed values are supplied.

| Variable | Production requirement |
| --- | --- |
| `UNIVERSITY_COPILOT_BACKEND_ENV` | Explicit `production`; typos fail |
| `UNIVERSITY_COPILOT_DATABASE_URL` | PostgreSQL URL with database, host and credentials |
| `DATABASE_URL` | Production-only fallback if the prefixed URL is unset |
| `UNIVERSITY_COPILOT_PUBLIC_URL` | Public HTTPS origin, no credentials/path/query; not loopback |
| `OPENAI_API_KEY` | Backend-only, nonempty secret; never a university/ChatGPT device secret |
| `UNIVERSITY_COPILOT_DEVICE_TOKEN_DAYS` | Positive finite lifetime (default 365) |
| `UNIVERSITY_COPILOT_TRANSCRIPTION_MODEL` | Reviewed model (existing default retained) |
| `UNIVERSITY_COPILOT_TRANSCRIPTION_CREDITS_PER_MINUTE` | Positive approved service-credit rate |
| `UNIVERSITY_COPILOT_TRANSCRIPTION_PRICING_VERSION` | Explicit configured version |
| `UNIVERSITY_COPILOT_REASONING_PRICING_JSON` | Valid strict prices for every effective stage model |
| `UNIVERSITY_COPILOT_REASONING_PRICING_VERSION` | Explicit configured version |
| `UNIVERSITY_COPILOT_TEMP_DIRECTORY` | Absolute writable ephemeral directory, separate from durable data |
| `PORT` | Future Railway-injected process port; passed explicitly to Uvicorn |

Text/visual model and stage overrides retain their existing names. All enabled
models must be priced. Limits/timeouts must be positive and finite. Production
requires the current transcription, text and visual feature prices when AI
execution is enabled; this does not
change prices or enable paid fallback on the desktop. Pricing remains an operator
decision. `UNIVERSITY_COPILOT_TRANSCRIPTION_PROVIDER_MICRODOLLARS_PER_MINUTE`
remains optional accounting metadata, default zero; it is not the service credit
rate. Placeholder/key syntax checks do **not** prove provider authorization,
model availability, actual prices or network connectivity.

URL forms `postgres://`, `postgresql://` and `postgresql+psycopg://` normalize to
synchronous **psycopg 3** (`psycopg[binary]`). Percent-encode reserved password
characters. Other PostgreSQL drivers are deliberately unsupported here. Pool
pre-ping is enabled, SQL parameters are hidden, and PostgreSQL isolation is set to
READ COMMITTED for the user-row-lock financial boundary. Review connection TLS
and certificate requirements against the actual database endpoint before hosting;
this phase has not verified Railway networking or certificates.

No CORS middleware is enabled: the native desktop does not require browser CORS.
Do not introduce wildcard credentialed CORS. The public URL is a validation/operating
contract, not a desktop URL update, proxy-trust setting or enforced Host allowlist.
Railway HTTPS termination, forwarded-header trust and network restrictions still
need acceptance testing. Never expose a development HTTP listener publicly.

### Explicit migration commands — disposable or future empty targets ONLY

Install the updated backend manifest in the chosen environment. Alembic never
loads `.env` files, uses no URL from `alembic.ini`, and never falls back to the
running backend/pilot URL. Operators must set the distinct
`UNIVERSITY_COPILOT_MIGRATION_DATABASE_URL` for the intended target.

Offline PostgreSQL SQL review (does not contact any server):

```powershell
$env:UNIVERSITY_COPILOT_MIGRATION_DATABASE_URL = 'postgresql+psycopg://fixture:fixture@unused.invalid/empty_fixture'
python -m alembic -c backend/alembic.ini upgrade head --sql
Remove-Item Env:UNIVERSITY_COPILOT_MIGRATION_DATABASE_URL
```

Repeatable disposable SQLite round-trip/metadata/financial verification:

```powershell
python -B -m pytest -q tests/test_backend_phase8a1_preparation.py
```

The tests create fresh temporary files; they never target `backend/*.db`.
Direct SQLite migration commands require
`UNIVERSITY_COPILOT_ALLOW_DISPOSABLE_SQLITE_MIGRATION=1`. Do not enable this for a
pilot database. An unversioned existing schema is refused even with that flag.

**Later, after explicit authorization and creation of a NEW EMPTY disposable
PostgreSQL test database**, set its migration URL privately in a separate shell,
then use:

```powershell
# Only after checking that the selected database is the disposable empty target:
python -m alembic -c backend/alembic.ini upgrade head
python -m alembic -c backend/alembic.ini current
python -m alembic -c backend/alembic.ini check
```

The 8A.1 baseline creates eight tables and their current indexes, primary/foreign
keys, uniqueness and check constraints. It contains frozen DDL operations, not a
live `Base.metadata.create_all` shortcut. It does not import or seed pilot records.
Existing SQLite remains intentionally unversioned: do not run `stamp head`,
`upgrade`, or reset against it. Any future adoption requires a separate backup,
schema/data comparison and reviewed baseline plan; no such adoption is included.
Production refuses an absent/wrong migration head or missing tables, without DDL.
Head verification is not a general detector of manually edited schema drift.
The additive `8a2_recovery` head adds two execution/audit tables and immutable-audit
database guards. Startup then performs bounded financial recovery DML, never schema
migration. A recovery downgrade refuses a nonempty execution history.

### Future process/storage strategy (NOT a deployment instruction)

For a later reviewed Linux/Railway process, injected environment, one instance,
one Uvicorn worker, and a writable ephemeral directory, the expected start shape is:

```sh
# NOT YET DEPLOYED. PORT must already be set by the hosting environment.
mkdir -p /tmp/university-copilot
exec python -m uvicorn backend.app.main:create_app --factory --host 0.0.0.0 --port "$PORT" --workers 1
```

Keep metadata, balances, reservations, job state and retained results in managed
PostgreSQL, never the container filesystem. Audio copies use the configured temp
directory and normal `finally` cleanup. Linux multipart spooling should use a
pre-created matching `TMPDIR`; spooling occurs before our audio-copy size check.
Hard process kills bypass cleanup; a retention/startup sweep needs design and
tests. The image must verify media dependencies including ffprobe fallback.
No durable raw-audio store, object storage, worker queue or recovery daemon is
implemented in this subphase.

### Blocking acceptance work before hosted pilot or desktop cutover

1. Execute/review the baseline on real disposable PostgreSQL. Test invitation
   races, concurrent reservations/settlements, same-key AI submissions, expiry and
   rollback under READ COMMITTED. Static SQL and SQLite tests are not substitutes.
2. Validate Phase 8A.2 recovery on real PostgreSQL under restart/concurrent load.
   Jobs still execute synchronously within HTTP requests. Job-linked active holds
   now remain reserved beyond expiry; stale dispatch requires reconciliation.
   Never blindly retry paid work, auto-release uncertain holds or assume a restart
   recovers a provider result that was never persisted.
3. Verify host/proxy request/upload limits and shutdown grace against bounded
   120-second provider calls. Add ingress upload limits before multipart spooling,
   temp cleanup after crashes, and an explicit retention schedule (reasoning purge
   exists; transcription result purge does not). One instance still has concurrent
   request threads and does not solve durability.
4. Verify HTTPS, database TLS, trusted proxy behavior, secrets, liveness versus
   readiness, backups/restore, connection budget and privacy-safe operational logs.
   `/health` reports process/configuration flags, not a provider probe, recurring
   database check, job recovery guarantee or validation of API authorization.
5. Only after a separate provisioning authorization: deploy an isolated acceptance
   service, create new pilot identities/invites and deliberate new credit grants,
   accept end-to-end behavior, then approve **one** desktop URL/device re-pairing
   cutover. Keep the current local service intact until then. No automatic transfer
   of users, tokens, balances, ledger entries or jobs; no permanent switcher.

See the [Phase 8A.1 audit](../docs/ai_architecture_audit/21_phase8a1_backend_deployment_preparation.md)
for concurrency details, known limitations and verification results. This phase
does not establish hosted readiness and does not provision any Railway resources.

## Phase 8A.2: durable paid-job fence and reconciliation

The original eight-table baseline and local command are preserved. The second
revision adds a per-job execution receipt and an append-only manual decision.
SQLite development bootstrap will add these tables on the **next explicit app
start**; this task does not open or modify the existing pilot file. Production
continues to require an explicit operator migration before startup.

Each paid call now has two durable boundaries before network I/O: a committed
reservation/job and a committed exclusive dispatch claim. State is RESERVED ->
RUNNING -> MEASURED -> COMPLETED/KNOWN_FAILED, or NEEDS_RECONCILIATION when the
provider outcome/usage is uncertain. Idempotent submissions replay stored state.
Provider SDK retries remain zero. Identity/financial transactions are closed
before long provider calls. No queue, worker service or automatic paid retry was
introduced; inputs are not persisted for replay.

Active reservations linked to jobs remain reserved after their timer expires,
including legacy paid jobs without a receipt. Standalone non-job holds retain
legacy expiry. A bounded startup scan (100 per category) and the explicit scan
command cancel safely unstarted jobs, settle aged metering receipts exactly once,
and mark stale dispatches uncertain. A dispatch lease is the provider timeout plus
120 seconds of grace. Lease expiry permits inspection, **not release or redispatch**.
An unresolved late result may still settle; an explicitly resolved job fences it.

Measured reasoning usage is saved before functional output validation; malformed
billable output still settles. Transcription service credits remain duration-based;
the inspected upload duration is the metering basis. A crash after provider success
but before saving any receipt remains uncertain: no local implementation can make
that external-provider/database boundary atomic. No provider lookup is implemented.

### Read-only inspection and bounded detection

Use a separate admin shell with the **intended** backend environment already set.
Do not execute these against pilot data as a test. These commands operate on the
configured database; production still verifies the migration head first.

```powershell
python -m backend.admin inspect-ai-jobs --limit 100
python -m backend.admin inspect-ai-resolutions --limit 100
# This command changes recovery state/settles proven receipts; it never calls a provider:
python -m backend.admin reconcile-ai-jobs --limit 100
```

Repeat a bounded scan if more records remain. Inspection prints IDs, phase, held
credits, lease and measured amounts only. Decision inspection omits free-text
reason/evidence/usage fields. Authenticated owner job retrieval also exposes a
small recovery summary, preserving normal result access and existing ownership rules.

### Explicit manual resolution — only after stopping execution

Stop all backend instances and ensure no request can still execute before resolving
an uncertain hold. Wait until its dispatch lease has expired. The required
`--confirm-execution-stopped` is an operator attestation, not proof provided by a
lease or automatic process discovery. Back up the target database first.

For a provider-confirmed **nonbillable** outcome, use an evidence/ticket reference,
never credentials, full requests, transcripts or images in reasons:

```powershell
python -m backend.admin resolve-ai-job --job <JOB_UUID> --decision release --credits 0 --reference <UNIQUE_CASE_REFERENCE> --reason "Provider confirmed no billable execution" --evidence-kind provider_nonbillable_confirmation --evidence-reference <PRIVATE_CASE_REFERENCE> --usage-basis "No billable work confirmed" --actor <ADMIN_ID> --confirm-execution-stopped
```

For documented provider usage, save a small JSON file **outside source control**:
reasoning requires `input_tokens`, `cached_input_tokens`, `output_tokens`,
`reasoning_tokens`, `total_tokens`, optionally `image_tokens`; transcription requires
only `duration_ms`, exactly matching the saved inspected duration. The command
recomputes the service charge from saved pricing (or the saved duration charge),
requires the explicit credits to match and rejects missing/guessed/malformed evidence.

```powershell
python -m backend.admin resolve-ai-job --job <JOB_UUID> --decision settle --credits <VERIFIED_CREDITS> --reference <UNIQUE_CASE_REFERENCE> --reason "Verified provider metering" --evidence-kind provider_metered_usage --evidence-reference <PRIVATE_CASE_REFERENCE> --usage-basis "Recorded usage at saved pricing version" --usage-file <PRIVATE_METERING_JSON_PATH> --actor <ADMIN_ID> --confirm-execution-stopped
```

The service trusts a privileged administrator to verify the external evidence; a
text reference is not cryptographically checked against the provider. If no evidence
can be recovered, keep the hold visible and escalate. Do not invent usage, classify
unknown work as nonbillable, change SQL directly, or release solely due to elapsed time.

For a permanently unrecoverable outcome, a separate authorized business decision
may accept the unknown provider expense and waive charging the user. This is not
evidence that provider execution was free. After stopping all execution and lease
expiry, the explicit risk-acceptance path is:

```powershell
python -m backend.admin resolve-ai-job --job <JOB_UUID> --decision waive_uncertain --credits 0 --reference <UNIQUE_CASE_REFERENCE> --reason "Operator accepts expense of unrecoverable outcome" --evidence-kind operator_risk_acceptance --evidence-reference <APPROVAL_CASE_REFERENCE> --usage-basis "Usage and provider cost unknown; no amount inferred" --actor <ADMIN_ID> --confirm-execution-stopped --accept-unknown-provider-cost
```

This explicitly releases the hold and fences any late result. The audit stores
NULL calculated/waived amounts and NULL usage, rather than inventing a zero provider
cost. Only the user debit is known to be zero. It is never chosen by a timer,
startup scan, generic release command or automated recovery policy.

If verified usage computes a service charge **above the reservation**, automatic
settlement stops and holds the reservation. The only supported bounded resolution
is an explicit operator write-off of the excess: use the same settlement command
with `--credits` equal to the full reservation and `--cap-to-reservation`. The audit
records calculated credits, actual debit and waived excess, without altering usage
or charging beyond the hold. The normal command never silently clips a charge.
This is a service-credit write-off, not an assertion of provider dollar cost.

Decision plus settlement/release commits in one transaction. Repeating identical
arguments returns the same decision; a changed decision/reference conflicts.
ORM and SQLite/PostgreSQL triggers reject decision UPDATE/DELETE, including direct
SQL DML. Database superusers/owners can still disable/drop guards; production role,
backup and access policy are separate acceptance requirements. Generic credit
release/settle commands cannot bypass recovery guards for active paid jobs.

### Validation and remaining deployment block

```powershell
# Offline by default; no real accounts or provider calls:
python -B -m pytest -q tests/test_backend_phase8a2_recovery.py
# Explicit optional real PostgreSQL harness; refuses to claim success without opt-in:
python -B backend_phase8a2_postgres_check.py
```

The PostgreSQL runner requires `UNIVERSITY_COPILOT_RUN_POSTGRES_ACCEPTANCE=1`,
`UNIVERSITY_COPILOT_POSTGRES_DISPOSABLE_CONFIRMED=1`, and
`UNIVERSITY_COPILOT_POSTGRES_TEST_URL` for a new empty **local** database whose name
starts `uc_8a2_test_`. `UNIVERSITY_COPILOT_POSTGRES_EXPECTED_DATABASE` must also
match its exact database name. It refuses nonlocal, nonempty and nonfixture targets, with no
fallback to the pilot URL. Default pytest runs skip these tests as **UNEXECUTED**;
the explicit runner fails when setup is missing.

At the end of Phase 8A.2 real PostgreSQL acceptance was **BLOCKED / UNEXECUTED**.
Phase 8A.3 subsequently executed the original seven tests on an isolated Railway
PostgreSQL database through a loopback SSH tunnel: **7 passed, 0 skipped**.
The expanded Phase 8A.3 PostgreSQL run passed **13 tests, 0 failures, 0 skips**,
including process-crash recovery, manual reconciliation and rollback.
See the [Phase 8A.3 acceptance report](../docs/ai_architecture_audit/23_phase8a3_railway_postgres_acceptance.md)
for expanded coverage, exact results, cleanup and remaining deployment blockers.

### Railway PostgreSQL acceptance through an existing tunnel (Phase 8A.3)

With the virtual environment active, the existing authenticated Railway CLI and
an already established loopback PostgreSQL tunnel:

```powershell
python -B backend_phase8a3_railway_postgres_check.py --run --project <RAILWAY_PROJECT_ID> --port 15432 --service Postgres --environment production --railway-cli "$env:APPDATA\npm\node_modules\@railway\cli\bin\railway.exe"
```

This command reads service credentials in memory, verifies the connection, creates
one uniquely named empty test database, checks its actual identity/search path,
runs fake-provider PostgreSQL tests, then drops only the database it created after
checking its name/OID/owner. It never targets the existing `railway` database's
application schema. It requires explicit creation permission and fails without
credentials or isolation; no SQLite fallback, provider calls or app deployment.
Credentials are not placed in command arguments, reports or env files. Exact
non-secret test logs and cleanup summaries remain in ignored `.staging/phase8a3/`.
The SSH tunnel and PostgreSQL service remain running. Deployment and desktop
cutover still require separate acceptance and authorization.

## Phase 8A.4: Railway staging preparation (not deployed)

The repository now contains `railway.json`, `backend/Dockerfile`, a deny-default
`.dockerignore`, exact direct staging dependency pins and
`backend/.env.staging.example`. The image uses Python 3.12 and a nonroot process,
includes ffprobe, starts one worker on `0.0.0.0:$PORT`, and checks `/ready`.
It has not yet been built or deployed; no staging URL is assigned.

The hosted launcher requires explicit production mode, deployment label `staging`,
`UNIVERSITY_COPILOT_AI_EXECUTION_ENABLED=0`, a private `*.railway.internal` database
reference and exact `UNIVERSITY_COPILOT_EXPECTED_DATABASE`. This explicit keyless
mode leaves capabilities unavailable and refuses AI requests without any hold or
provider call. Normal development defaults and the local Uvicorn path are unchanged.
Do not put the local desktop API key or pilot credentials in staging configuration.

After separate Git/deployment authorization, configure the new API service from
the staging example and the exact reviewed pushed revision. Use a deliberate
**one-time** Pre-Deploy Command for the intended empty staging target:

```sh
python -m backend.railway_runtime --confirm-staging-target migrate
```

Set a bounded job timeout, run only one migration actor, and remove that temporary
pre-deploy setting after the initial successful deployment. The checked-in start
command only verifies schema and reconciles jobs; it never migrates or create-alls.
Guarded operator commands run inside the remote API container:

```sh
python -m backend.railway_runtime --confirm-staging-target admin -- inspect-ai-jobs --limit 100
```

Do not run these commands against local pilot data. Database overrides are refused.
The launcher requires PostgreSQL TLS encryption; certificate identity verification
and a least-privilege role still need hosted validation.

Production requests now have pre-parser body limits and a 30-second upload deadline,
safe validation/internal errors, and readiness checks that return no DB details.
Hosted concurrency is bounded; access logs and exception values are suppressed.
Hard-crash audio copies are swept only in the dedicated container directory on
guarded startup. Existing reasoning retention remains lazy/CLI-based; transcript
purging, backup/restore rehearsal, real hosted restart/load/HTTPS checks and any
separately capped paid provider smoke remain gates.

**Deployment is blocked by uncommitted Phase 8A.1–8A.4 changes.** This task does not
authorize committing/pushing them. See the
[Phase 8A.4 audit/runbook](../docs/ai_architecture_audit/24_phase8a4_railway_fastapi_staging.md)
for the variable checklist, exact setup sequence, cost controls, remote acceptance
matrix and remaining operator actions. No app service, migration, synthetic remote
data, public endpoint or desktop cutover has been created.
