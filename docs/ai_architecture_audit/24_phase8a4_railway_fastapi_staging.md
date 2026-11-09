# Phase 8A.4: Railway FastAPI staging preparation

Historical preparation report. The first hosted deployment subsequently completed;
see [Phase 8A.5 evidence and current approval gates](25_phase8a5_staging_hardening.md)
for live configuration, remaining risks and the locally prepared hardening candidate.

## Audit before implementation (2026-11-08)

Inspected the Phase 8A.1–8A.3 reports, backend runbook, config/deployment validation,
factory, migrations/schema checks, auth/routes/schemas, financial dispatch/recovery,
reasoning/upload handling, dependency manifest, Git status and Railway service metadata.

Concrete findings before changes:

- Current branch `ui-redesign`, HEAD `fe20a5e`; Phase 8A.1–8A.3 remain uncommitted.
  The GitHub repository is private (verified through GitHub). A GitHub deployment
  of the present pushed revision would omit these changes. **Remote deployment is
  blocked until separately authorized commit/push and exact-revision review.**
- Railway authentication works. The linked `university-copilot` project has only
  `Postgres` in its `production` environment; there is no FastAPI staging service.
  No resource/service/domain/variable/database changes were made during this audit.
- Production rejects missing API credentials and unconfigured prices, preventing
  safe non-AI auth/credit staging. A separate explicit AI-disabled mode is needed.
- `/health` is configuration liveness, not recurring database/schema readiness.
  Production factory already checks the Alembic head without DDL, then performs
  bounded job reconciliation. This contract must be retained.
- Transcription checks 12 MiB only after multipart parsing/spooling. Reasoning has
  an early 3 MiB JSON limit. Hosted upload streaming needs a pre-parser bound,
  deadline and concurrency/resource budget. Local development behavior is retained.
- Normal audio finally-cleanup exists; hard kills bypass it. Reasoning results have
  a 24-hour lazy/CLI purge; transcripts have no scheduled retention purge. A
  keyless staging service can validate infrastructure but cannot certify paid jobs.
- No tracked container/Railway build configuration, exact backend deployment
  dependency set, safe hosted launcher or controlled staging migration wrapper
  exists. No Docker/Podman executable is available locally for an image build.
- PostgreSQL acceptance previously passed 13 real cases; backup/restore, hosted
  HTTPS, host restart, upload limits and service budgets have not been accepted.

Preparation will address the small deployment/configuration gaps and test them
offline. It will not bypass the uncommitted-code stop condition, reopen the SSH
tunnel, perform a remote migration, create a billable service, run paid providers,
commit/push or change the local desktop/pilot database.

## Implemented preparation

| File | Purpose |
| --- | --- |
| `railway.json` | Root-context Docker build; one replica; `/ready` health gate; bounded restart attempts; zero configured overlap and 150-second drain |
| `backend/Dockerfile`, `.dockerignore` | Python 3.12, nonroot process, ffprobe/CA certificates, backend/shared contracts only; deny-default context excludes local env/session/database/material files |
| `backend/requirements-staging.txt` | Exact direct backend dependency versions already exercised locally; installed alongside the supported-range manifest |
| `backend/.env.staging.example`, `.gitignore` | Non-secret Railway service variable template, tracked separately from local configuration |
| `backend/railway_runtime.py` | Explicit production + staging + AI-disabled guard, private database/exact target checks, TLS-required psycopg URL, controlled operator migration/admin commands, safe logs and startup orphan-audio cleanup |
| `backend/app/{config,deployment,reasoning}.py` | Explicit execution switch; missing key/pricing allowed only with execution disabled; capabilities and request paths remain unavailable even if a stray key exists |
| `backend/app/hosted_http.py`, `main.py`, `reasoning_http.py` | Production-only pre-parser size/deadline bounds, sanitized validation/internal errors, no automatic trailing-slash redirects behind the HTTPS proxy |
| `backend/app/routes/health.py` | Preserve `/health`; add `/ready` database/schema read checks with generic failure and a safe deployment label |
| `tests/test_backend_phase8a4_staging.py`, backend runbook, this report | Offline policy tests, setup/run/acceptance instructions and truthful blockers |

The normal local Uvicorn command and development defaults remain supported.
No migrations or financial algorithms were changed. There is no startup
`create_all` in production and no automatic migration/pre-deploy command in the
tracked Railway configuration. Startup still reconciles bounded persisted jobs.

The image has **not been built**: Docker/Podman is absent locally and a Railway
build/deployment is blocked by the Git checkpoint. Exact direct dependencies are
pinned; transitive dependencies, base image tag and Debian packages are not a
complete immutable image lock. Linux image install/import/ffprobe behavior still
needs actual build verification; Windows imports are not proof of that build.

## Git and authorization checkpoint

Nothing was staged, committed, pushed, or deployed in this phase. The reviewed
backend changes from 8A.1–8A.4 must be committed and pushed with **separate explicit
approval** before connecting a deployment to the new revision. Do not upload the
uncommitted working tree through `railway up` to bypass the brief's stop condition.
Keep unrelated `docs/ai_architecture_audit.zip`, local secrets/data and `.staging/`
out of the commit. Do not change/merge the production branch automatically.

After that checkpoint, provisioning requires explicit confirmation of one new API
service, its public HTTPS endpoint, the intended staging DB migration, and the
user's Railway compute spending limit. No paid provider execution is authorized.

## Railway variables and manual provisioning sequence (NOT EXECUTED)

Reuse project `university-copilot`, existing `Postgres`, and the same Railway
environment (`production` is the current Railway namespace). Create a **separate**
API service named, for example, `copilot-staging`; its application label is
`staging`. Do not duplicate PostgreSQL or import pilot data. Do not infer that the
Railway namespace name makes this an accepted production backend.

1. After approval, push the reviewed commit and select its exact branch/revision
   in the private GitHub repository. Create the API service with automatic first
   deploy paused/staged until variables and the controlled migration are set.
   Use repository root `/`, `railway.json`, and `backend/Dockerfile`.
2. Configure the service variables from `backend/.env.staging.example` in Railway.
   Set `DATABASE_URL` using **`${{Postgres.DATABASE_URL}}`**, not a copied public
   proxy URL or local SSH URL. The launcher rejects hosts outside
   `*.railway.internal` and requires exact `UNIVERSITY_COPILOT_EXPECTED_DATABASE`.
   Verify the reference really resolves to the private host. The existing `railway`
   database must be explicitly designated synthetic staging-only and rechecked for
   emptiness before initial migration; earlier emptiness is not perpetual proof.
3. Required non-secret settings: `UNIVERSITY_COPILOT_BACKEND_ENV=production`,
   `UNIVERSITY_COPILOT_DEPLOYMENT_LABEL=staging`,
   `UNIVERSITY_COPILOT_AI_EXECUTION_ENABLED=0`,
   `UNIVERSITY_COPILOT_BACKEND_VERSION=phase8a4-staging`, exact expected DB name,
   `UNIVERSITY_COPILOT_PUBLIC_URL` using the generated HTTPS hostname,
   `UNIVERSITY_COPILOT_TEMP_DIRECTORY=/tmp/university-copilot`, and seven-day test
   device lifetime. Railway injects `PORT`; the image sets `TMPDIR` and prepares it.
   Leave **OPENAI_API_KEY absent**. Do not supply fabricated transcription/reasoning
   prices. No signing secret is invented: device authentication uses hashed opaque
   credentials. Keep all real DB credentials in Railway's service-variable storage.
4. Set a user-approved compute budget/alert before starting workloads. Keep one
   replica/worker; begin with a reviewed small service resource ceiling (e.g.
   512 MiB RAM, 0.5 vCPU if the plan supports it), then measure actual image/RSS
   and request behavior. These are proposed limits, **not configured or measured**.
   No persistent API volume is needed. Never mount/copy the local SQLite file.
5. Generate an HTTPS domain for the API **only**, select the injected port, and
   configure the public URL before launch. Railway private connectivity requires
   services in the same project environment. No SSH tunnel is needed or reopened.
   Do not create a PostgreSQL TCP proxy as part of hosted operation. An existing
   public proxy, if any, has not been changed by this phase.
6. Use the deliberately authorized one-time pre-deploy job described below for
   migration, with a bounded pre-deploy timeout (e.g. 120 seconds). Launch only the
   exact approved revision. Remove that temporary pre-deploy setting after the
   first successful migration/deployment; it is not in `railway.json` and must not
   become an undocumented migration on every redeploy.

Railway's [private networking](https://docs.railway.com/networking/private-networking)
uses internal DNS and encrypted WireGuard transport. The launcher additionally
requests PostgreSQL `sslmode=require` and a five-second connect timeout. This
requires encryption but does **not** verify the PostgreSQL certificate's hostname;
certificate validation and a least-privilege application role remain acceptance
work. No internal TLS handshake has been executed from a hosted API container yet.

## Controlled migration and administration

The following is the **one-time** API service Pre-Deploy Command after approving
the target and commit. It executes separately from the API worker, queries actual
database/user/search path, and then calls the existing Alembic head migration:

```sh
python -m backend.railway_runtime --confirm-staging-target migrate
```

The confirmation flag precedes the action. The launcher requires production mode,
AI disabled, staging label, private PostgreSQL host, and the exact expected DB name
before connecting. Its read-only target check precedes DDL. Existing Alembic guards
refuse unversioned nonempty schemas; the operator must also establish that the
whole database is dedicated to staging. Never stamp/import the local pilot schema.
Migration failure blocks startup; do not bypass it with `create_all`.

Railway [pre-deploy jobs](https://docs.railway.com/deployments/pre-deploy-command)
run in the private network using service variables and the built image, before the
API starts. They use a separate container and do not persist local files. Set the
job timeout explicitly. Only one migration actor should run; do not simultaneously
run a local Alembic command or a second deploy. Remove the one-time job afterward.

Once the API container is running, use its **remote service shell**, not the local
desktop shell, for guarded admin operations. For example, with a synthetic user ID:

```sh
python -m backend.railway_runtime --confirm-staging-target admin -- create-user --name Phase8A4-Synthetic-A
python -m backend.railway_runtime --confirm-staging-target admin -- add-credits --user STAGING_USER_UUID --amount 100 --type promotional --reference PHASE8A4-SYNTHETIC-100
python -m backend.railway_runtime --confirm-staging-target admin -- credit-balance --user STAGING_USER_UUID
python -m backend.railway_runtime --confirm-staging-target admin -- credit-history --user STAGING_USER_UUID
python -m backend.railway_runtime --confirm-staging-target admin -- inspect-ai-jobs --limit 100
python -m backend.railway_runtime --confirm-staging-target admin -- inspect-ai-resolutions --limit 100
```

Replace `STAGING_USER_UUID` only with the synthetic staging identity. Database URL
overrides (including argparse abbreviations) are refused by the wrapper. Invite
creation and device activation must be captured in a private local automation
buffer; the existing `create-invite` CLI emits its secret once. Do not copy its raw
output, Authorization header, invite, device token or API response into reports or
shared logs. Revoke synthetic credentials after acceptance. No remote synthetic
users, invites, top-ups, reservations or jobs have actually been created yet.

## Hosted acceptance matrix

| Check | Current status | Required hosted evidence |
| --- | --- | --- |
| CLI authentication/project/service inventory | EXECUTED / PASSED, read-only | Only existing Postgres observed |
| Private GitHub repository | EXECUTED / PASSED, metadata | New deploy revision still uncommitted |
| Image build, Linux imports and ffprobe | BLOCKED / UNEXECUTED | Successful build from approved pushed commit |
| Public HTTPS handshake, `/health`, `/ready` | BLOCKED / UNEXECUTED | Generated hostname, valid TLS, safe JSON and actual DB readiness |
| Missing/malformed production variables | OFFLINE PASSED; HOSTED BLOCKED | Failed isolated staged startup without secret logs |
| Invite activation, `/me`, invalid/revoked device | OFFLINE existing regressions; HOSTED BLOCKED | Synthetic-only HTTPS requests with private token capture |
| Cross-user jobs/ledger/balance/reservations | OFFLINE existing regressions; HOSTED BLOCKED | Two synthetic nonadmin users cannot retrieve one another's data |
| Promotional synthetic credits/inert connection job | OFFLINE existing regressions; HOSTED BLOCKED | Persistent remote IDs/history and no paid work |
| AI capabilities unavailable without key | OFFLINE PASSED; HOSTED BLOCKED | All capabilities false; paid requests 503, no hold/debit |
| Oversized/invalid/chunked/slow upload | OFFLINE PASSED; HOSTED BLOCKED | 413/415/408/422 as appropriate, unchanged balance, no provider call |
| Structured failures and safe logs | OFFLINE PASSED; HOSTED BLOCKED | No body, tokens, DSNs, prompts or exception values in hosted logs |
| Restart/redeploy with synthetic stranded jobs | OFFLINE PASSED; HOSTED BLOCKED | Identities/credits/inert jobs persist, unstarted release, uncertain holds retained |
| Audited reconciliation/idempotency | 13-case PostgreSQL phase passed previously; HOSTED BLOCKED | Quiescent synthetic jobs resolved once across hosted restart |
| Retention/purge and backup/restore rehearsal | PROCEDURE ONLY / UNVERIFIED | Disposable restore clone; never overwrite staging source |

No API service/domain has been provisioned, so **there is no staging HTTPS
endpoint to report**. No Railway migration, public request or hosted restart was
executed. A local mock, an authenticated Railway CLI, and prior PostgreSQL tests
are not hosted acceptance. Phase 8A.4 remote acceptance is **BLOCKED**, not passed.

## Request, restart, logging and retention policy

Hosted ingress buffers only up to each request budget before FastAPI multipart or
JSON parsing: audio body at most configured file limit (default 12 MiB) plus
64 KiB multipart overhead, reasoning body at most 3 MiB, other bodies 64 KiB.
Content-Length can reject immediately; streaming without that header is counted.
Upload receive is bounded at 30 seconds and uses a spooled temp file, not an
unbounded memory list. Multipart type and existing audio suffix/type/duration checks
remain; disabled AI never reserves or calls providers. Unsupported media may fail
with capability-unavailable first while AI is disabled; do not call that live
media/provider acceptance.

The launcher limits Uvicorn concurrency to eight connection/tasks, one worker,
five-second keepalive and 150-second graceful shutdown; provider timeout must not
exceed 120 seconds. Excess concurrency may return 503. Hard platform termination
can still interrupt requests. Known audio copies in the dedicated container temp
directory are removed on next guarded startup; ambiguous/symlink/large sweeps stop
for inspection. Normal request completion/failure closes/unlinks temporary buffers
and audio copies. No raw recording archive or persistent image store is introduced.

Railway's [network limits](https://docs.railway.com/networking/public-networking/specs-and-limits)
currently allow active HTTP requests up to 15 minutes, close them after five idle
minutes, and require request uploads within five minutes. The application uses a
tighter 30-second upload policy. Those published limits do not prove acceptable
behavior for 90-second recordings or real provider latency; no paid smoke has run.
The initial hosted launcher **requires AI off**, so enabling paid work requires a
separately reviewed later change and a small explicit provider spending cap.

Startup verifies migration head then performs bounded reconciliation. It never
replays provider calls or frees uncertain holds solely because a lease expired.
The provider-success/database-receipt gap remains uncertain. No queue/durable
input replay or guaranteed recovered transcript is claimed.

`/health` retains its existing contract; `/ready` queries DB/schema and returns a
generic 503 on failure without provider calls or DDL. Railway's deployment
[healthcheck](https://docs.railway.com/deployments/healthchecks) is not continuous
monitoring; configure an external readiness monitor and alerts later. Uvicorn
access logs are disabled; runtime logs emit only severity/event and exception
class, omitting message text/tracebacks/headers/body/SQL parameters. This deliberately
reduces diagnostics until a reviewed richer structured event contract is available.
Proxy headers are not blindly trusted; production trailing-slash redirects are
disabled to avoid accidental HTTP Location values behind TLS termination.

Reasoning has the existing 24-hour lazy purge and guarded `purge-reasoning-results`
admin command. No retention scheduler or transcript-result purge has been added.
Schedule a reviewed purge and decide synthetic transcript cleanup before any
real-data pilot. No local or remote existing result was purged in this task.

## Backup/restore, rollback and stopping

Backup availability/enabled state is **not verified**. Railway documents manual and
scheduled [volume backups](https://docs.railway.com/volumes/backups), with daily,
weekly and monthly retention policies. The dashboard's actual plan, volume and
schedule must be checked; do not assume a backup exists because Postgres is healthy.
[PITR](https://docs.railway.com/volumes/point-in-time-recovery) is a separately
configured option; neither its prerequisites nor archive/restore health were
verified or enabled here.

Before migrations, take a secret-safe logical PostgreSQL dump or verified managed
backup. Keep exports outside Git, with access controls and a documented retention
period. Prefer matching PostgreSQL 18 `pg_dump`/`pg_restore`, using private execution
or a separately approved temporary tunnel and credentials supplied through a
private process environment/password file, never a URL in command history.
Restore only to a separately created disposable clone database/service; verify
revision, row counts, identities, ledger sums and recovery/audit records there.
Do not use a volume-restore button on the staging source to rehearse a destructive
restore. No dump, snapshot or restore drill ran in this phase; this remains a gate.

Before release rollback, verify that the old image understands the current schema
and job states. Rolling back an image does not roll back financial history.
Never automatically downgrade `8a2_recovery` with execution/audit history; its guard
intentionally refuses destructive downgrade. Prefer a forward fix and backup.
Stop the **API service only** via its Railway deployment controls when needed;
leave Postgres and its volume intact. Drain current requests before restart,
then inspect uncertain jobs; do not regenerate idempotency keys to force retry.
No admin UI is introduced (Phase 8B deferred), and no desktop cutover occurs.

## Resource cost and remaining gates

No billable API resource was created. A future API container consumes additional
RAM/CPU/egress while the existing Postgres service continues its own usage. See
Railway's current [plans and usage pricing](https://docs.railway.com/pricing/plans)
and [trial limits](https://docs.railway.com/pricing/free-trial); no fixed monthly
bill or remaining trial credit is asserted here. Configure user-approved alerts
and hard [compute usage limits](https://docs.railway.com/pricing/cost-control)
before provisioning. A workspace hard stop can affect the existing database too;
choose it deliberately rather than silently altering shared billing settings.

Remaining gates: separate Git checkpoint approval; exact pushed revision; agreed
resource/spend limits; image build; explicit empty staging DB designation; controlled
migration; public HTTPS and private TLS/role validation; the hosted matrix above;
backup/restore drill; hosted restart/timeout/load observations; retention scheduling;
and a separately capped provider smoke later. No final production initialization,
desktop re-pairing or permanent local/remote switcher is authorized.

## Verification actually executed

- Full offline `python -B -m pytest -q ... tests lecture_note_pipeline/tests
  --ignore=tests/test_backend_phase8a2_postgres.py`: **437 passed, 14 subtests
  passed**, 153.18 seconds, two existing Starlette/httpx/anyio warnings. New staging
  coverage contributes 22 cases; all use disposable injected databases/fakes.
- Final staging + existing identity/health regression subset after the production
  redirect adjustment: **29 passed**, 20.81 seconds. Earlier Phase 8A.1–8A.4 focused
  policy/recovery/safety run: **98 passed** before the final three additional cases.
- Materials: **83 run, 82 passed, 1 existing skip**; Materials disambiguation:
  **39 passed**; Materials lecture notes: **19 passed**; Plan: **37 passed**;
  optional AI Phase 1: **9 passed**; capability Phase 2: **19 passed**.
- Current opt-out run of the real PostgreSQL module: **13 SKIPPED / UNEXECUTED**,
  explicitly requiring opt-in. Port 15432 was checked and remains closed after the
  user's tunnel-close request. No new tunnel/database was created for this phase.
  The prior **13 real PostgreSQL passes belong to Phase 8A.3**, not this run. A
  fresh real PostgreSQL regression remains required before accepting deployment.
- Private GitHub metadata and Railway service inventory were read successfully;
  repository remains private and only the existing Postgres service was observed.
- Changed/candidate text files were checked for the actual locally configured
  secret values without printing them: **0 matches**. No tracked credential/DB
  files were found by the path check; `git diff --check` passed. This is not a claim
  of a general external security audit.

Non-secret local logs are retained under `.staging/phase8a4/`, including
`offline-pytest.txt`, `final-focused.txt`, and the six standalone regression logs.
No Docker build, Railway API deployment, migration, public HTTPS request, hosted
restart, provider call or backup/restore ran. No credentials or private AI outputs
were copied to the report. Local SQLite data, Uvicorn configuration, device
credentials, desktop URL, ChatGPT/Neptun/Moodle settings/sessions and the closed
tunnel were unchanged. No commit, push, merge or release was made; the unrelated
audit ZIP was not modified.

**Phase 8A.4 preparation is reviewable; hosted deployment/acceptance is BLOCKED at
the explicit Git/deployment checkpoint. Phase 8B admin UI and the later one-time
desktop cutover remain deferred.**
