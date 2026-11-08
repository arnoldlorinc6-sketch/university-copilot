# Phase 8A.2: PostgreSQL acceptance and job reconciliation

## Failure-state design (before implementation)

| Durable evidence | Job/recovery state | Financial action | Expiry/restart policy |
| --- | --- | --- | --- |
| Reservation committed; dispatch not claimed | RESERVED | Hold until claim or safe cancellation | Restart may atomically cancel before dispatch and release |
| Dispatch marker committed before provider call | RUNNING | Hold | Expiry never frees funds; stale lease becomes NEEDS_RECONCILIATION |
| Known provider rejection before billable work | KNOWN_FAILED | Release exactly once | Terminal; never retry provider under same key |
| Provider success with validated metering within hold | MEASURED | Persist evidence then settle exactly once | Restart settles saved evidence even if result was lost |
| Metered result fails functional validation | KNOWN_FAILED, billable | Settle measured charge, return failure | No second charge or provider replay |
| Timeout, connection loss, process death, missing/over-limit usage | NEEDS_RECONCILIATION | Hold; no invented charge | No timer release, no automatic provider replay |
| Crash after dispatch marker, even before actual network send | NEEDS_RECONCILIATION | Conservatively hold | Cannot prove non-dispatch; explicit audited resolution |
| Settlement/result commit succeeded; response lost | COMPLETED / billable failure | Replay saved result/state | Same idempotency key never redispatches |
| Repeated/concurrent submission | Existing persisted state | No new hold/charge | One conditional dispatch claim; uniqueness and financial locks |
| Standalone non-AI reservation expires | Existing generic expiry | No paid work at risk | Legacy non-AI expiry retained |
| Legacy paid job lacks new execution record | Conservatively uncertain | Hold even beyond expiry | Detect/import recovery metadata only; never repeat paid work |
| Outcome/usage permanently unrecoverable | Uncertain until explicit operator risk acceptance | Optional audited waiver; user debit zero, provider cost/usage remain unknown | Requires stopped execution, expired lease and acceptance of unknown provider expense; never automatic |

Plan: add two small additive tables (execution receipt and immutable manual decision),
keep the Phase 8A.1 baseline intact, fence dispatch with a committed conditional
transition, persist measured usage before validation/settlement, reconcile at startup
and by explicit CLI. No queue, provider lookup, input persistence or paid retry.
Generic release/settle must not bypass an uncertain paid-job guard. Manual release
requires documented non-billable evidence and stopped execution; manual settlement
requires explicit credits and metering basis. All decisions are transactional,
bounded, immutable, and idempotent. Legacy local bootstrap adds tables only on a
future explicit app start; no real pilot database is opened by this work.

PostgreSQL availability: Docker, Podman, postgres and psql were not found on PATH.
Real PostgreSQL tests are **UNEXECUTED / BLOCKED** until a disposable local server
is supplied. Offline work continues; there is no Railway deployment or cutover.

## Implemented mechanism

The existing eight-table `8a1_initial` revision is preserved. The additive
`8a2_recovery` head creates `ai_job_executions` and `ai_job_resolutions`, their
constraints/indexes and append-only audit triggers. A downgrade refuses nonempty
execution history. Existing SQLite bootstrap adds the two tables only when the
user next explicitly starts that backend; no pilot file was opened by this work.
Production still verifies the migration head and never auto-runs schema DDL.

Reservation, job, detail and RESERVED execution record commit together. A second
transaction takes the reservation/user locks and conditionally claims dispatch.
Only after that commit returns may the provider call occur. The token is an
internal fence, not an API credential; it never appears in GET/admin summaries.
Concurrent submissions replay the existing job/key, or a safe conflict; a second
dispatch claimant is rejected. Transcription now also reconciles a uniqueness
race to the existing matching detail. Provider input validation remains unchanged.

The dispatch lease is the configured provider timeout plus 120 seconds. It is a
detection deadline, not proof of nonbillability. A stale RUNNING job becomes
NEEDS_RECONCILIATION. A late result from the original token may still finish an
unresolved job; an operator resolution fences it. New instances may safely cancel
RESERVED work before dispatch: if a live request was about to claim it, that claim
loses and returns a safe HTTP 409 without provider execution. This deliberately
prefers cancelling unstarted work over uncertain replay.

Measured service credits/usage are persisted in a separate receipt before result
validation/settlement. Normal completion atomically settles once and writes result
and terminal state. If interrupted, an aged MEASURED receipt is settled by recovery
under the same canonical key, with `result_interrupted` if the functional result
was not saved. Recovery waits for that lease rather than interfering with a live
result-validation window. Malformed billable reasoning output is charged from its
validated usage. Transcription credits continue to use inspected input duration;
numeric provider usage is supplementary, not invented token billing.

**Exact expiry fix:** `credit_balance`, write-time expiry and effective reservation
status no longer time-expire active job-linked holds. Standalone non-job holds keep
their old expiry semantics. New RESERVED jobs release safely when cancelled by
recovery; dispatched/uncertain and legacy paid jobs remain held. Generic CLI
release/settle operations cannot bypass paid-job recovery authorization. Recovery
also conservatively imports legacy active paid holds as uncertain; it does not infer
unstarted work from an absent receipt. Old historical data may already reflect
spending permitted before this fix: no fabricated credit grants or retroactive
ledger edits are attempted to erase that possible legacy discrepancy.

Startup performs a bounded scan (100 legacy records and 100 candidates). The same
scan is available explicitly with a limit up to 1000; repeat bounded batches when
needed. It never imports provider inputs, replays provider calls or auto-releases
uncertainty. Identity transactions are committed/closed before synchronous AI
execution so database connections are not held through long provider I/O. Financial
transactions also end before I/O. No auth/login/TOTP/desktop/routing logic changed.

## Administrative resolution and audit

New commands in `backend.admin`:

- `inspect-ai-jobs --limit 100`: sanitized nonterminal job IDs, phase, held/measured
  credits and lease. No prompts, results, bearer tokens or evidence contents.
- `reconcile-ai-jobs --limit 100`: bounded state-changing detection/settlement of
  proven receipts; no provider I/O.
- `resolve-ai-job`: explicit stopped-execution attestation, expired lease, evidence
  kind/reference, bounded actor/reason/usage basis and unique decision reference.
- `inspect-ai-resolutions --limit 100`: decision IDs, amounts and time only, without
  evidence/reason/usage text.

Resolution accepts only uncertain active holds. A release requires zero charge and
`provider_nonbillable_confirmation`; a settlement requires `provider_metered_usage`,
a bounded JSON evidence file and explicit credits matching the saved price snapshot.
Reasoning usage is validated strictly and the charge recomputed. Transcription
requires the exact saved inspected duration and saved duration charge. No inferred
provider dollar cost is recorded. Missing evidence, guesses, inconsistent usage,
wrong amounts and a live lease are rejected. Evidence references are operator
attestations: the service cannot cryptographically verify external provider records.

Verified service charges above the hold are never debited automatically. An operator
may explicitly choose `--cap-to-reservation`, charge exactly the hold, and waive the
excess. The decision stores the true calculated charge, debit and waived difference,
with the full verified usage; no silent clipping or fabricated usage/cost. This is
an explicit service-credit write-off. Without evidence, the hold remains visible
until escalated; a timeout never releases it.

For a permanently unrecoverable provider outcome, a distinct `waive_uncertain`
decision requires `operator_risk_acceptance`, a decision/approval reference, stopped
execution, an expired lease and `--accept-unknown-provider-cost`. It explicitly
accepts any provider expense and waives charging the user, instead of claiming the
provider was nonbillable. The audit stores NULL usage and NULL calculated/waived
amounts; only the zero user debit is known. A late result is fenced, and no provider
replay occurs. This is a human-authorized business-risk decision, not automatic
recovery, an invented cost or a generic release bypass. Without that authorization
and recorded approval, an unrecoverable hold stays pending.

One transaction performs financial resolution, terminal fencing and append-only
audit insertion. Identical replay returns the same decision; different arguments
conflict. An evidence reference reused on a different job conflicts. ORM hooks and
SQLite/PostgreSQL UPDATE/DELETE triggers prevent mutation of decisions through ORM
or direct DML. A database owner/superuser can still disable/drop guards; segregated
production roles, backups and access policy remain necessary. No admin web UI exists.

See [the backend runbook](../../backend/README.md#explicit-manual-resolution--only-after-stopping-execution)
for exact commands. Stop **all** backend instances, verify in-flight execution has
ended, back up the intended database, wait for the lease and then resolve. A lease
alone does not justify the required stopped-execution assertion. CLI environment
must deliberately select the intended database; none of these commands were run
against the real local pilot.

Owner job retrieval exposes only recovery phase, measured credits and whether admin
review is needed, alongside existing owner-visible results. It does not expose
internal claim tokens or raw audit fields. Existing ownership restrictions remain.

## Disposable PostgreSQL setup — supplied, NOT EXECUTED

Neither PATH checks nor the usual Windows Docker/Podman/PostgreSQL installation
locations yielded an available server/runtime. No Docker installation or cloud
service was created. The seven real PostgreSQL tests are **UNEXECUTED / BLOCKED**.
Generated PostgreSQL SQL and SQLite tests are not PostgreSQL transaction evidence.

When a local Docker runtime is available, use a fresh PowerShell admin-test shell
and the active project venv. The following creates only a new loopback-bound
disposable container, uses a random test password without printing it, then removes
the **exact container it created**. Do not replace its test URL with the pilot URL.
An image pull uses network/disk space; these commands have not been executed here.

```powershell
$pgContainerName = 'uc-8a2-' + [Guid]::NewGuid().ToString('N')
$pgRandomBytes = New-Object byte[] 24
$pgRandom = [Security.Cryptography.RandomNumberGenerator]::Create()
$pgRandom.GetBytes($pgRandomBytes)
$pgRandom.Dispose()
$pgTestPassword = ([BitConverter]::ToString($pgRandomBytes)).Replace('-', '')
$env:POSTGRES_PASSWORD = $pgTestPassword
$pgContainerId = $null
try {
    $pgContainerId = docker run --detach --name $pgContainerName --label university-copilot.disposable=phase8a2 --publish 127.0.0.1:55432:5432 --env POSTGRES_USER=uc_test --env POSTGRES_DB=uc_8a2_test_acceptance --env POSTGRES_PASSWORD postgres:17
    if ($LASTEXITCODE -ne 0) { throw 'Disposable PostgreSQL creation failed; do not run acceptance tests.' }
    $pgReady = $false
    for ($pgAttempt = 0; $pgAttempt -lt 30; $pgAttempt++) {
        docker exec $pgContainerId pg_isready -U uc_test -d uc_8a2_test_acceptance *> $null
        if ($LASTEXITCODE -eq 0) { $pgReady = $true; break }
        Start-Sleep -Seconds 1
    }
    if (-not $pgReady) { throw 'Disposable PostgreSQL did not become ready.' }
    $env:UNIVERSITY_COPILOT_POSTGRES_TEST_URL = "postgresql+psycopg://uc_test:${pgTestPassword}@127.0.0.1:55432/uc_8a2_test_acceptance"
    $env:UNIVERSITY_COPILOT_RUN_POSTGRES_ACCEPTANCE = '1'
    $env:UNIVERSITY_COPILOT_POSTGRES_DISPOSABLE_CONFIRMED = '1'
    python -B backend_phase8a2_postgres_check.py
    if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL acceptance failed; do not deploy.' }
} finally {
    if ($pgContainerId) {
        $pgLabel = docker inspect --format '{{ index .Config.Labels "university-copilot.disposable" }}' $pgContainerId
        if ($pgLabel -eq 'phase8a2') { docker rm --force $pgContainerId }
    }
    Remove-Item Env:UNIVERSITY_COPILOT_POSTGRES_TEST_URL -ErrorAction SilentlyContinue
    Remove-Item Env:UNIVERSITY_COPILOT_RUN_POSTGRES_ACCEPTANCE -ErrorAction SilentlyContinue
    Remove-Item Env:UNIVERSITY_COPILOT_POSTGRES_DISPOSABLE_CONFIRMED -ErrorAction SilentlyContinue
    Remove-Item Env:POSTGRES_PASSWORD -ErrorAction SilentlyContinue
    Remove-Variable pgTestPassword -ErrorAction SilentlyContinue
    Remove-Variable pgRandomBytes -ErrorAction SilentlyContinue
}
```

If the port is occupied, choose a new loopback port consistently; never reuse an
existing database/container or remove something merely because its name resembles
this test. No persistent Docker volume is created. For Podman, an operator may use
the equivalent commands after reviewing its local runtime; no Podman run is claimed.
Record the actual server/image/driver versions when this test eventually runs.

The harness refuses nonlocal hosts, names not prefixed `uc_8a2_test_`, nonempty
schemas, arbitrary URL query options and missing opt-in/disposable confirmation.
Connection timeout is bounded. Migration credentials never default to any backend
URL. It first applies 8A.1, inserts a synthetic earlier-revision record, applies
8A.2, reruns migrations and compares metadata/reflection. It then covers foreign
keys/indexes, timezone/UUID/numeric rollback, separate-process simultaneous
reservations, duplicate paid submissions with a fake provider, concurrent settlement,
audit DML guards, and pool dispose/reconnect. It does **not** claim a PostgreSQL
server-restart test: an actual server stop/start acceptance remains outstanding.
Default pytest skips the seven integration tests with UNEXECUTED reasons. The
explicit runner exits nonzero if setup/opt-in is missing; no SQLite fallback exists.

## Offline verification actually executed

- `python -B -m pytest -q tests lecture_note_pipeline/tests`: **399 passed**, **14
  subtests passed**, **7 skipped (all PostgreSQL, UNEXECUTED)**; two existing
  Starlette/httpx/anyio deprecation warnings. Includes Phases 3–7 and Skip-all.
- Phase 8A.2 recovery tests: **25 cases**, including three actual child-process
  `os._exit` deaths after reservation, dispatch and measurement; new factory/DB
  connections recover without a second fake-provider call. Synthetic orphan audio
  is explicitly removed by the test, demonstrating that SIGKILL bypasses finally.
- Phase 8A.1 preparation + recovery subset: **63 passed**, including empty-database
  upgrade/downgrade and refusal to downgrade a nonempty recovery history.
- Materials: **83 run, 82 passed, 1 existing skip**; disambiguation **39 passed**;
  lecture notes **19 passed**; Plan **37 passed**; Phase 1 optional AI **9 passed**;
  Phase 2 capability **19 passed**. All are offline fakes.

The tests cover expiry accounting, generic-release bypass prevention, unstarted
cancellation, leased measurement protection, metered-result loss, known nonbillable
release, malformed billable output settlement, missing/over-limit usage holds,
concurrent dispatch, manual evidence checks, idempotency/immutability/raw-SQL guards,
explicit overage write-off, legacy schema/data preservation, owner-only recovery
summary and safe admin output. The earlier-revision SQLite fixture preserves user,
ledger and legacy job data when upgrading to the new recovery revision.

## Operational limitations and remaining Railway blockers

- Real PostgreSQL migration, lock/concurrency, trigger and reconnect behavior remain
  unverified. Do not provision/deploy based on static SQL or skipped tests.
- The provider-success/receipt-commit gap is inherently uncertain without provider
  lookup or a stronger external execution contract. No queue is falsely claimed to
  solve that gap. A lost functional result may be charged from proven metering and
  reported failed; no private input/result can be reconstructed by this mechanism.
- Graceful shutdown is not relied upon. Hard kills preserve the dispatch/receipt
  boundary but may leave temporary audio. Ingress multipart limits, crash-safe temp
  sweeps, result retention scheduling and actual host/proxy timeouts remain hosting
  acceptance work. No request replay occurs during recovery or shutdown.
- Provider SDK clients retain `max_retries=0`; desktop HTTP calls do not introduce a
  retry loop here. Idempotency protects the same user/key, not a brand-new key supplied
  for semantically identical work. Operators/clients must not regenerate keys to
  force retry of an uncertain paid job.
- Use one backend instance initially; multiple threads/processes still require
  tested financial locking. Recovery limits and leases require operational inspection.
  Human evidence verification and confirmation that all execution stopped are real
  administrative responsibilities, not properties guaranteed by the CLI flag.
- Public HTTPS, database TLS, production least privilege, pool/timeout budgets,
  backup/restore and real PostgreSQL server restart testing remain unaccepted.

## Uncommitted diff for review

Phase 8A.1 config, driver manifest, migration infrastructure and baseline are retained
uncommitted. Phase 8A.2 adds:

- `backend/app/job_recovery.py`, `audit_guards.py`: receipt/fencing/recovery/inspection/
  validated manual resolution and database-level audit guards.
- `backend/app/models.py`, `credits.py`, `main.py`: additive execution/audit metadata,
  protected job-linked holds, nested-safe SQLite write boundary and bounded startup scan.
- `backend/app/transcriptions.py`, `reasoning.py`: committed dispatch and receipt
  boundaries, safe race replay and terminal/uncertain states; no provider retry.
- `backend/app/routes/{transcriptions,reasoning,jobs}.py`, `schemas.py`: close identity
  transactions before provider I/O and expose a sanitized recovery summary.
- `backend/admin.py`: bounded inspection/scan and evidence-backed resolution commands.
- `backend/migrations/versions/8a2_recovery.py`: additive frozen migration and guarded
  downgrade; `8a1_initial.py` is unchanged from Phase 8A.1.
- `tests/test_backend_phase8a2_{recovery,postgres}.py`,
  `backend_phase8a2_postgres_check.py`: offline failure tests and fail-loud optional
  real-PostgreSQL harness. Existing Phase 5B expectations now distinguish uncertainty;
  historical-fixture settlement is explicitly marked as pre-recovery seed data.
- `tests/test_backend_phase8a1_preparation.py`: expected head now includes 8A.2.
- `backend/README.md`, this document: failure table, exact setup/teardown, manual
  resolution policy, observed tests and explicit non-readiness statement.

No Railway deployment/resources, desktop URL/token changes, Neptun/Moodle/TOTP/UI/
Plan/routing changes, real SQLite pilot data/schema operations, paid AI calls,
commit or push occurred. The unrelated existing audit ZIP remains untouched.
