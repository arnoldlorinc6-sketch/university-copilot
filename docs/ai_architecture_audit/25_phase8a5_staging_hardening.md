# Phase 8A.5 — staging hardening, Phase I

Date: 2026-11-09 (Europe/Budapest). **Phase I complete; activation, backup/restore
and privilege changes await separate approvals.** This is a synthetic staging
assessment, not production or real-data acceptance.

## Verified baseline and changes made

Repository `arnoldlorinc6-sketch/university-copilot`, branch `ui-redesign`.
Live commit remains `8e28d4c03ed31c5ac1b775b0e1fde8fefb51767c`; deployment
`fdff0ed7-59af-404c-9019-806a029b5ccd`, SUCCESS, one running API instance.
Endpoint: https://university-copilot-production.up.railway.app . The application
label is staging; the Railway environment is named production. PostgreSQL database
`railway`, revision `8a2_recovery`, private network and TLS enabled. Autodeploy is
OFF; repository/branch remain connected; active pre-deploy command is empty.

Only local candidate source/tests/docs/tooling changed. No commit, push, live
configuration change, ownership adoption, deployment, restart, role/grant change,
migration, backup activation or restore occurred in Phase I. Local backend process,
SQLite, desktop configuration and credentials were untouched. The unrelated audit
ZIP remains excluded from this work.

Candidate changes:

- Hosted-only launcher keep-alive 5 → 1 second, retaining one worker, concurrency
  limit 8, five-second DB connect timeout and 150-second graceful shutdown.
- A fixed `http_concurrency_rejected` log event for Uvicorn's exact no-argument
  concurrency warning; arbitrary log messages/arguments remain suppressed.
- Optional `UNIVERSITY_COPILOT_DATABASE_SSL_ROOT_CERT`: validate an absolute CA
  file and require `sslmode=verify-full`; invalid files fail before connection.
  An unset option retains existing encrypted `require` mode. No silent fallback
  from a configured, invalid CA to unverified encryption.
- Verified **public CA certificate only** in
  `backend/certificates/railway-staging-root-ca.crt`, with a narrowly scoped Docker
  context inclusion. No private key, password or connection string is included.
  This file is not trusted by the running service until separately approved.
- API-only, externally managed variables IaC under `.railway/`; pinned SDK and
  TypeScript lockfile; pure evaluation/type/scope checks. No root application npm
  dependencies or Python runtime requirements were added.
- Bounded, read-only `backend_phase8a5_reliability_smoke.py`; no auth, retries,
  provider calls, POSTs or database writes. Maximum 20 requests, concurrency 1,
  minimum 0.25-second spacing. Records safe response metadata and body hashes.

## A. Reliability evidence and limits

| Evidence | Measurement | Interpretation |
| --- | --- | --- |
| Prior 8A.4 burst | 14 sequential `/me` calls: 12 × 401, 2 × 503 | Historical observation; original request IDs/body signatures were not captured |
| Hosted keep-alive probe, Nov 9 10:12–10:13 CET | 12 `/health` calls, 0.5-second spacing, concurrency 1: 12 × 200; median 258 ms, max 656 ms | No 502, 503, 504 or transport errors in this window |
| Hosted close-connection probe, 10:26 CET | 16 `/me` calls, 0.25-second spacing, concurrency 1: 16 × 401; median 453.5 ms, max 625 ms | Correct unauthenticated behavior; no transport/server errors |
| Loopback socket regression, legacy timeout | Seven idle connections, 1.25-second pause, eighth connection: 503 | Reproduces connection-count admission rejection without DB, provider or Railway |
| Same regression, candidate one-second timeout | Idle connections expire; new request: 200 | Demonstrates the mitigation locally |
| Seven active partial uploads, candidate timeout | New request still 503 after 1.25 seconds | Active-work backpressure remains; no concurrency/resource increase |
| Last-hour API metrics | Average ~0.081 GB RAM, peak 0.0945 GB; average ~0.0028 vCPU, peak 0.0292 | No observed CPU/RAM saturation during inspection |
| Read-only DB inspection | Two connections (one inspection active, one idle), max_connections 100 | No observed database connection exhaustion |
| Recent structured runtime events | 59 INFO, 4 WARNING; no logged exception classes; no tested DB secret matches | Historical warnings are generic; cause cannot be conclusively attributed |

Historical warning timestamps: 2026-11-08 20:15:16.855Z, 20:16:18.189Z and two at
20:17:08.464Z. Existing sanitized logs omit the warning message and access/request
IDs, so they cannot prove which warnings correspond to a given HTTP request.
Current deployment ID has not changed; the observed probes were outside a
deployment/restart window. No current cold-start or readiness failure was observed.

Uvicorn's installed HTTP implementation checks both connection count and active
task count against `limit_concurrency`. Idle sockets therefore consume the same
budget. The observed defect is local admission behavior; edge connection reuse
is a plausible hosted trigger, **not a demonstrated Railway fault**. Hosted 503
resolution is **not claimed**: today's bounded protocol did not reproduce them.

`/health` is liveness without a database query; `/ready` queries DB/schema. Startup
verifies schema and reconciles bounded recovery work before serving. SQLAlchemy
uses pool_pre_ping, default pool size 5/max_overflow 10/pool timeout 30 seconds;
there is no evidence supporting a pool or allocation increase. Provider retries,
ledger semantics and dispatch/settlement code were not changed.

Railway's deployment healthcheck does not continuously monitor uptime. See
[official healthchecks documentation](https://docs.railway.com/deployments/healthchecks).
Uvicorn graceful shutdown is 150 seconds, but actual Railway overlap/draining are
null; platform draining parity is a separate decision below.

Reproduce the modest live probe (read-only):

```powershell
python -B backend_phase8a5_reliability_smoke.py --url https://university-copilot-production.up.railway.app --requests 12 --interval 0.5
python -B backend_phase8a5_reliability_smoke.py --url https://university-copilot-production.up.railway.app --path /me --requests 16 --interval 0.25 --close
```

Post-approval criterion: deploy the exact reviewed new SHA, repeat both protocols
with no unexpected 5xx/transport errors, maintain readiness and AI-disabled
capabilities, and inspect the specific rejection event. A continued failure means
the mitigation is insufficient; preserve request IDs and investigate rather than
increase limits or retry transactions. This small sample cannot establish an SLA.

## B. Backup policy and restore rehearsal

Live inventory: one existing `postgres-volume`, 500 MB capacity, ~108.97 MB used,
READY, mounted at `/var/lib/postgresql/data`. **No backups and no backup schedules.**
Project subscription type is `trial`; workspace plan reports HOBBY. Those are
different fields. Effective project limits explicitly report maxBackupsCount=0
and maxBackupsUsagePercent=0. Do not assume workspace naming grants this project
backup eligibility. Archive mode is off, archive_timeout=0, and no WAL_ARCHIVE
variables were present. PITR is not configured.

For a 2–3-person synthetic pilot, propose daily backups retained six days; weekly
and monthly tiers are unnecessary initially. Conditional incremental storage rate
is $0.15/GB-month. Six completely independent copies of today's ~0.109 GB would
be ~0.654 GB, ~**$0.10/month backup storage**, before metadata, growth, eligibility,
plan minimums and discounts. Actual copy-on-write increments may be smaller. This
is not an available trial feature or an approved spending increase. Obtain an
actual eligibility/plan quote before activation; do not silently convert plans.

Railway snapshots are incremental volume backups. Restoring through the ordinary
snapshot UI stages a replacement mount and redeploy; never use that flow on the
active staging service for a rehearsal. A snapshot listing alone proves neither
transaction consistency nor application recovery. See
[backup semantics/retention](https://docs.railway.com/volumes/backups) and
[published storage rates](https://docs.railway.com/pricing/plans).
PITR would additionally provision archival storage and change/redeploy database
configuration; recovery creates another service. It remains unapproved and is
unnecessary for this initial synthetic pilot. See
[PITR](https://docs.railway.com/volumes/point-in-time-recovery).

**Restore rehearsal: UNTESTED.** No suitable local PostgreSQL/Docker tools were
found, and no service/database/volume was created. Proposed no-extra-Railway-service
rehearsal for separate approval:

1. Provision PostgreSQL 18 tools in an isolated local workspace directory, without
   changing the installed local backend or system configuration. Verify provenance
   and local tool versions. Otherwise quote an isolated disposable Railway target
   and its time/resource cap before proceeding.
2. Read-only verify the source is `railway` at `8a2_recovery`, and that all users
   remain the known synthetic fixtures. Stop if real/unrecognized data appears.
3. Capture a transaction-consistent custom-format `pg_dump`, no global roles,
   no owner or ACL restoration. Run the matching server tool through authenticated
   SSH; credentials stay in the remote process environment. A suitable remote
   command is `pg_dump -h localhost -U postgres -d railway -Fc --no-owner --no-acl`
   with PGSSLMODE=verify-full and PGSSLROOTCERT set to the verified CA path in the
   process environment. Stream to a protected, encrypted, ignored artifact; never
   print binary dump output or place it in Git. Agree encryption/recovery-key
   custody and retention before export.
4. Start an isolated loopback-only temporary PostgreSQL 18 cluster under
   `.staging/phase8a5-restore-<run-id>` with a new unused port. Use a fresh empty
   database named `uc_8a2_test_8a5_restore_<run-id>` and a separate disposable
   credential. Verify resolved paths, identity and empty target before restore.
   No tunnel/public Postgres exposure and no active volume restore.
5. Use `pg_restore --exit-on-error --no-owner --no-acl --dbname <fixture-db>` with
   connection information in the test process environment, never a URL in logs.
   Do not use --clean, an existing application database, or a downgrade.
6. Validate revision, row counts, both synthetic IDs, posted/reserved totals,
   jobs, resolution audits, revoked devices and ledger sums against the source
   snapshot. Expected A: posted 96/reserved 0; B: posted 30/reserved 0. Confirm
   provider-free tests cannot double-settle in the restored fixture. Never run
   the destructive disposable suite against the application database.
7. Record actual elapsed restore time and checksum, then stop only that temporary
   cluster. Retain/delete encrypted fixture archives under the agreed policy.

Proposed RPO is <=24 hours only once a daily job demonstrably runs and alerts on
failure; currently there is no backup-backed RPO. Target RTO <=60 minutes is an
untested objective, not a promise. Before source recovery, restore and validate a
separate target, obtain cutover approval, stop API writers, check uncertain jobs,
and switch only after verification. Do not free uncertain holds just to resume.

## C. TLS identity and privilege assessment

Observed connection: TLSv1.3 / TLS_AES_256_GCM_SHA384. Leaf CN localhost; SAN includes
localhost and postgres.railway.internal; leaf expires 2029-02-04. System-CA
verify-full failed (untrusted CA); using the leaf itself as a trust anchor also
failed. The actual issuing root was read over authenticated Railway SSH from
the server's configured public CA file. **verify-full with that issuing root
passed against the private hostname and correct database.** No credentials,
trust settings, grants or production variables were changed for this probe.

Public CA PEM SHA-256, normalized LF:
`a6d2251ddffda80512e0840c87148f792fa700405906ad73adb253f5882cc85a`.
The root is public certificate material, not the signing key. Source file is
`backend/certificates/railway-staging-root-ca.crt`. Retrieve/compare the trusted
root again before rollout. A recreated Postgres service, changed issuer or
certificate rotation requires explicit trust-anchor review. Alert before expiry;
renew the server certificate with the private hostname SAN; test old/new chains
during any planned CA overlap. Never accept a newly observed CA automatically.

The reviewed image candidate includes this public root. Activating verification
requires a separate approved API variable:

```text
UNIVERSITY_COPILOT_DATABASE_SSL_ROOT_CERT=/app/backend/certificates/railway-staging-root-ca.crt
```

This changes neither DATABASE_URL nor passwords. A bad/missing file fails closed.
Until activated, current transport remains encrypted without explicit hostname
identity verification. Under an approved rollout, rollback is to the prior image
and prior variable set; reverting verification is a deliberate temporary return
to the documented residual risk, not an automatic fallback. See
[libpq TLS verification](https://www.postgresql.org/docs/current/libpq-ssl.html).

The only observed login role is postgres, with superuser, CREATE ROLE/DB,
replication and BYPASSRLS privileges; postgres owns all 11 public tables. Runtime,
admin and migrations currently share its effective privilege. This is excessive
for pilot application execution.

Propose two non-superuser logins, runtime and migration, with distinct credentials
and a tightly scoped schema/object ownership plan. Runtime needs CONNECT, schema
USAGE, SELECT/INSERT/UPDATE on application tables, and SELECT on alembic_version;
no observed backend path needs DELETE, schema CREATE or role/database creation.
Validate the exact matrix against all recovery/admin transactions on a disposable
restore first. Migration owns only app schema objects, handles future default
grants and Alembic DDL; never blanket REASSIGN OWNED BY postgres across databases.
Keep privileged URLs out of the runtime service. Operator admin uses an explicit
guarded process; no new remote admin endpoint is proposed. Existing target guards
must still validate DB, user and search_path.

**No role/grant/ownership or secret change implemented.** Required approval:
create scoped roles, transfer only inventoried objects, set and verify grants,
stage the runtime reference and perform a bounded deploy. Rollback retains the
old credential/reference and role access until all synthetic CRUD/recovery/admin
checks pass; do not drop roles, revoke break-glass access or rotate old secrets
as part of initial activation. Credential rotation is another explicit decision.

## D. IaC and effective settings

The current official docs confirm legacy files stop being read on **2026-12-01**.
TypeScript IaC is GA; `config plan` is read-only. See
[Railway IaC](https://docs.railway.com/infrastructure-as-code).

Important correction to the earlier report: the live API's railwayConfigFile is
null, and `config migrate status` reports **no live service reading Config as
Code**. The generator's local-file discovery message does not establish live
ownership. This new service currently relies on platform settings; the deadline
does not mean its existing dashboard values disappear. The old file nevertheless
creates misleading configuration expectations and should be retired at checkpoint.

Generated from CLI 5.71.0, `.railway/railway.ts` declares only the existing API under
named partial university-copilot. SDK railway 3.16.0 / TypeScript 7.0.2 are pinned
in `.railway/package-lock.json`. Pure evaluation is deterministic, TypeScript and
scope checks pass. Two consecutive live plans report **No changes**, empty change
sets, unmanaged variables, no staged patches and no deployments. No ownership
has been adopted. CLI `config stage` is not a supported IaC staging workflow;
use read-only planning and the approval gate before apply.

| Setting | Actual baseline | Candidate / decision |
| --- | --- | --- |
| Source/root | Approved repo, ui-redesign, `/` | Same |
| Build | DOCKERFILE, backend/Dockerfile, V3 | Same |
| Start | python -m backend.railway_runtime serve | Same |
| Healthcheck | /ready, 120 seconds | Same |
| Replicas | iad: 1 | Same, no allocation override |
| Restart | ON_FAILURE, 3 retries | Same effective default, retry count explicit |
| Pre-deploy | Empty | Explicit [] |
| Overlap / draining | null / null in active instance and resolved manifest | Unmanaged/unchanged; legacy JSON's 0/150 are not effective |
| Domain | Existing generated HTTPS origin | Externally preserved |
| AI and other nine variables | Approved allowlist; AI=0, key absent | Externally preserved, not imported/decrypted |
| Autodeploy | OFF | Externally preserved; verify again after activation |
| Postgres / volume | Existing private resources | Excluded from named partial |

Current API variable allowlist (reference syntax, no resolved secret):

```text
DATABASE_URL=${{Postgres.DATABASE_URL}}
UNIVERSITY_COPILOT_AI_EXECUTION_ENABLED=0
UNIVERSITY_COPILOT_BACKEND_ENV=production
UNIVERSITY_COPILOT_BACKEND_VERSION=phase8a4-staging
UNIVERSITY_COPILOT_DEPLOYMENT_LABEL=staging
UNIVERSITY_COPILOT_DEVICE_TOKEN_DAYS=7
UNIVERSITY_COPILOT_EXPECTED_DATABASE=railway
UNIVERSITY_COPILOT_PUBLIC_URL=https://university-copilot-production.up.railway.app
UNIVERSITY_COPILOT_TEMP_DIRECTORY=/tmp/university-copilot
```

OPENAI_API_KEY is absent. The optional CA trust-file variable above is proposed,
not part of the currently applied nine-variable configuration.

Do not run `config migrate cutover`: for this verified baseline it is unnecessary
and its documented command can redeploy a service. Keep the root legacy file
until the approved Git checkpoint; its removal and replacement of the legacy
manifest contract test should be reviewed together. If platform draining is to
be 150 seconds, explicitly approve that additional configuration change, then
measure graceful shutdown. Do not hide it inside a claimed zero-change migration.

See `.railway/README.md` for actual local check/plan commands and the Windows
subprocess PATH/SDK CLI-discovery issue. No global npm/PATH/CLI upgrades were made.

## Validation and evidence

- Backend offline regression: **198 passed**, 82.28 seconds; excludes the real
  PostgreSQL destructive disposable module. Existing Starlette/httpx/AnyIO
  deprecation warnings only. Real loopback tests cover idle admission and active
  backpressure; probe tests enforce budgets and metadata sanitization.
- Optional CA valid/invalid/missing/relative-path cases and safe log-event
  regression pass. Final trust-file path check repeated after changing the public
  certificate extension from .pem to .crt (keeps private-key ignore rules intact).
- Final protocol-targeted rerun: **6 passed**, exercising both h11 and httptools
  with the old idle timeout, candidate timeout, and active upload backpressure.
- TypeScript checking, deterministic SDK evaluation and IaC scope checks pass.
- Hosted read-only probes: 28/28 expected responses, verified public HTTPS; final
  /health and /ready are 200, AI capabilities unavailable. No new user activation,
  provider calls, jobs, credits, migrations or restart tests were run in Phase I.
- Read-only synthetic-state check: A remains 96/0/96, B 30/0/30; all synthetic
  device credentials remain revoked. This is persistence evidence, not a newly
  executed financial mutation/idempotency or restart acceptance test.
- Live config etag, SHA/deployment, instance count, pre-deploy and autodeploy
  checked unchanged. No new commit SHA or migration revision exists for Phase I.
- Candidate audit: 16 source/tooling/report files checked against the configured
  database secret and private-key markers; zero matches. The unrelated ZIP was
  excluded. `git diff --check` passed. This is not a general security audit.

Sanitized operator evidence is under ignored `.staging/phase8a5/`:
`live-snapshot.json`, `public-keepalive.json`, `public-close.json`,
`database-assessment.json`, `ca-verification.json`, `iac-plan-results.json`,
`logs-metrics.json`, `final-readonly.json`. Prior 8A.4 acceptance evidence remains
separate and is not counted again. Public CA is not a secret; raw logs, role
passwords, connection strings and credentials are not copied into this report.

## Approval checkpoint and next execution order

| Proposed action | Blast radius / cost | Rollback and approval boundary |
| --- | --- | --- |
| Checkpoint reviewed source and API-only IaC, commit/push to ui-redesign; adopt zero-change named partial; deploy exact new SHA with AI OFF | Existing API only; same instance/allocation; normal existing build/runtime usage, no new service or plan | Explicit Git/config/deployment approval required. Fresh plan must remain zero-resource-change. Verify SHA, autodeploy OFF, domain, variables and pre-deploy []; retain current image for rollback. |
| Activate bundled public CA via one new API trust-file variable | Existing API only; no password/reference change or extra resource | Separate explicit TLS activation approval. Stage/verify this one variable; deploy once with the approved candidate, verify actual sslmode/hostname, retain old settings for an explicit rollback decision. |
| Optional Railway draining=150s / overlap=0 | Existing API deploy lifecycle; differs from current effective settings | Explicit configuration approval; assess actual draining before claiming 150s platform grace. Do not include in the zero-change adoption implicitly. |
| Bounded post-deployment functional checks and controlled API restart | Synthetic users/jobs/credits only; no paid AI | Explicit mutation/restart approval; reuse safe 8A.4 orchestration and new probes, revoke fixture credentials, preserve uncertain holds and rollback image if appropriate. |
| Runtime/migration role split | Persistent DB privileges and credential references | Separate detailed role/grant/rollback approval after isolated restore testing; no destructive SQL or rotations by implication. |
| Backup activation or restore rehearsal | Current trial allows no volume backups; local tooling/export or separate paid target required | Choose/approve the exact encrypted export/restore target and tool provisioning, or quote plan/storage/service costs first. Never replace the active source volume. |

Recommended next approval is the reviewed code/Git/IaC checkpoint and one bounded
AI-disabled API deployment, with the trust-file activation explicitly included or
excluded. Request controlled restart acceptance explicitly too. Keep role changes,
spending/backup activation, desktop migration, real-data/paid-AI enablement and
Windows packaging outside that approval. Phase 8A.5 overall remains **partial**
until the selected live changes and recovery gates have actual evidence.
