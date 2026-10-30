# University Copilot backend — Phase 5B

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
should use PostgreSQL via `UNIVERSITY_COPILOT_DATABASE_URL`. The SQLAlchemy models avoid SQLite-only
domain behavior. Phase 4 deliberately defers Alembic while the service remains local-only:
`create_all` adds the credit tables without deleting Phase 3 data, while local development can use
the explicit reset command below. Formal Alembic migrations are mandatory before the first hosted
pilot database and before any subsequent hosted schema change.

SQLite credit writers use `BEGIN IMMEDIATE`, serializing all write transactions to prevent two
reservations from overspending. PostgreSQL uses owning-user row locks and permits unrelated users to
proceed concurrently. PostgreSQL remains the required hosted target.
No Neptun or Moodle identity, password, TOTP value, cookie, browser profile, university token,
download, or browser/session state belongs in this database.
