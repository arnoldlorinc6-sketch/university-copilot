# Temporary local backend command reference

These commands support the Phase 3 identity/device boundary and Phase 4 Copilot Credits ledger
during local development. Run them from the repository root unless stated otherwise.

## Install backend dependencies

```powershell
python -m pip install -r requirements-backend.txt
```

Installs FastAPI, Uvicorn, SQLAlchemy, Pydantic, and the other packages needed by the local backend.
The dependencies are kept in a separate requirements file so the desktop application does not need
the backend framework merely to start.

## Start the local backend

```powershell
python -m uvicorn backend.app.main:create_app --factory --host 127.0.0.1 --port 8000
```

Creates the FastAPI application, initializes the configured database schema, and serves the backend
on `http://127.0.0.1:8000`. Keep this terminal open while the desktop communicates with the backend.

## Configure a different local database

```powershell
$env:UNIVERSITY_COPILOT_DATABASE_URL = 'sqlite:///./backend/my_dev.db'
```

Selects the SQLAlchemy database used by the backend. If unset, the backend uses
`sqlite:///./backend/university_copilot_dev.db`.

## Configure the desktop backend address

```powershell
$env:UNIVERSITY_COPILOT_BACKEND_URL = 'http://127.0.0.1:8000'
```

Tells the desktop application which backend to contact. Loopback HTTP is allowed for development.
Any non-loopback backend URL must use HTTPS.

An optional request timeout can also be configured:

```powershell
$env:UNIVERSITY_COPILOT_BACKEND_TIMEOUT = '8'
```

The value is the maximum number of seconds the desktop HTTP client waits for a backend request.

## Check backend health

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

Calls the unauthenticated health endpoint. The current backend returns a healthy status and the
`phase4` service version.

## Create a pilot user

```powershell
python -m backend.admin create-user --name "Pilot A"
```

Creates an active user with the normal `user` role and prints the new UUID. The UUID identifies the
opaque University Copilot account and has no relationship to Neptun or Moodle identity.

Optional fields and the admin role can be supplied explicitly:

```powershell
python -m backend.admin create-user --name "Pilot administrator" --email "pilot@example.test" --role admin
```

## List users

```powershell
python -m backend.admin list-users
```

Lists user UUIDs, roles, statuses, display names, and optional email identifiers.

## Create a one-time invite

```powershell
python -m backend.admin create-invite --user USER_UUID --hours 24
```

Creates a high-entropy activation code for the specified user. The raw code is displayed once; only
its secure hash is stored in the database. Enter the code in the desktop's **Pilot backend** dialog.
The `--hours` value controls how long the unused invite remains valid.

## List invites

```powershell
python -m backend.admin list-invites
python -m backend.admin list-invites --user USER_UUID
```

Lists invite UUIDs, intended users, current states, and expiration times. The raw invite codes are
never shown by this command.

## Revoke an unused invite

```powershell
python -m backend.admin revoke-invite --invite INVITE_UUID
```

Invalidates an unused invite. An invite that has already activated a device cannot be revoked by
this command because it has already been consumed.

## List device sessions

```powershell
python -m backend.admin list-devices
python -m backend.admin list-devices --user USER_UUID
```

Lists device-session UUIDs, owning users, active/revoked states, and optional device labels. It does
not expose raw device credentials.

## Revoke a device session

```powershell
python -m backend.admin revoke-device --device DEVICE_UUID
```

Immediately invalidates the selected device credential on the backend. Subsequent authenticated
requests from that device receive an authentication failure.

## Disable a user

```powershell
python -m backend.admin disable-user --user USER_UUID
```

Disables the user account. All of that user's device credentials stop authenticating, and unused
invites for the user cannot activate new devices.

## Use a non-default database with an admin command

```powershell
python -m backend.admin --database-url sqlite:///./backend/my_dev.db list-users
```

Runs that administration command against the specified database without changing the environment
variable. The `--database-url` option must appear before the subcommand.

## Run the complete local boundary check

```powershell
python backend_phase3_check.py
```

Creates a temporary in-memory database and verifies user/invite creation, device activation,
authenticated `/me`, connection-test job creation and retrieval, device revocation, and rejection of
the revoked credential. It does not contact the internet, Neptun, Moodle, ChatGPT, or OpenAI.

## Add promotional credits

```powershell
python -m backend.admin add-credits --user USER_UUID --amount 1000 --type promotional --reference PROMO-001
```

Posts an immutable positive promotional ledger entry. Repeating the same reference with the same
parameters returns the existing entry; changing the parameters while reusing the reference is
rejected.

## Record a manually verified purchase

```powershell
python -m backend.admin add-credits --user USER_UUID --amount 2000 --type manual_purchase --reference PILOT-2026-0001
```

Records credits after an administrator has verified payment outside the application. Do not place
bank, card, account-login, or other payment secrets in its optional `--note`.

## Adjust, refund, or reverse credits

```powershell
python -m backend.admin adjust-credits --user USER_UUID --amount -50 --reason "Correction" --reference ADJUST-001
python -m backend.admin refund-credits --user USER_UUID --amount 50 --reason "Correction" --reference REFUND-001 --related-entry ENTRY_UUID
python -m backend.admin chargeback-credits --user USER_UUID --amount 2000 --reason "Verified chargeback" --reference CHARGEBACK-001 --related-entry ENTRY_UUID
```

Posts compensating entries without editing ledger history. Adjustments accept either sign. Refunds
are positive, while chargeback amounts are entered as positive values and stored as negative
reversals. Corrective operations require a reason. `chargeback-credits` requires a related purchase
or promotional entry and cumulative reversals cannot exceed that original top-up.

## Inspect credit balance and history

```powershell
python -m backend.admin credit-balance --user USER_UUID
python -m backend.admin credit-history --user USER_UUID --limit 100
```

The balance command reports posted, reserved, and available credits. History lists immutable ledger
entries newest first. The values are derived as follows:

```text
posted = sum of posted ledger entries
reserved = sum of non-expired active reservations
available = posted - reserved
```

The zero-cost `connection_test` job does not add a ledger entry or change these values.

## Reserve credits

```powershell
python -m backend.admin reserve-credits --user USER_UUID --amount 200 --reference job:JOB_UUID:reserve
```

Creates an active reservation when sufficient credits are available. Reservations reduce available
credits without changing posted balance. Optional arguments are `--job JOB_UUID` and
`--expires-minutes MINUTES`.

## Inspect reservations

```powershell
python -m backend.admin credit-reservations --user USER_UUID --limit 100
```

Lists the user's reservations, states, reserved values, and settled values.

## Settle or release a reservation

```powershell
python -m backend.admin settle-reservation --reservation RESERVATION_UUID --amount 137 --reference job:JOB_UUID:settle
python -m backend.admin release-reservation --reservation RESERVATION_UUID --reference job:JOB_UUID:release
```

Settlement posts a negative usage entry for the actual amount, closes the reservation, and makes any
unused amount available. Release closes the reservation without a charge. Both operations are
idempotent for exact replays. Settlement accepts a non-negative amount no larger than the original
reservation. A zero-credit settlement closes the reservation without creating a zero-value entry.

These reservation commands are infrastructure tests for future server-owned work. Current Plan and
lecture-note AI execution does not reserve, settle, or check credits.

## Read credits through the authenticated API

```powershell
$headers = @{ Authorization = "Bearer DEVICE_TOKEN" }
Invoke-RestMethod http://127.0.0.1:8000/credits/balance -Headers $headers
Invoke-RestMethod 'http://127.0.0.1:8000/credits/ledger?offset=0&limit=100' -Headers $headers
Invoke-RestMethod 'http://127.0.0.1:8000/credits/reservations?offset=0&limit=100' -Headers $headers
```

These endpoints are read-only and scoped to the user identified by the device token. Normal users
cannot add, adjust, refund, charge, reserve, settle, or release credits through HTTP. Avoid placing a
real device token in shell history; the example uses a placeholder to document the endpoint shape.

## Run the Phase 4 credit check

```powershell
python backend_phase4_credit_check.py
```

Checks grants, manual purchases, balance derivation, reservation, below-reservation settlement,
idempotency conflict handling, refund, and immutable history using an in-memory database.

## Run the pilot dialog check

```powershell
python backend_phase3_ui_check.py
```

Checks the optional desktop connection dialog with an in-memory credential store. It does not alter
Windows Credential Manager or contact a backend.

## Run the focused Phase 3 tests

```powershell
python -m pytest tests/test_backend_phase3.py tests/test_desktop_backend_phase3.py -q
```

Runs the offline backend, authorization, secure-storage adapter, desktop-client, and local roundtrip
tests.

## Run the focused Phase 4 tests

```powershell
python -m pytest tests/test_backend_phase4_credits.py tests/test_desktop_phase4_credits.py -q
```

Runs the offline ledger, idempotency, immutability, reservation, settlement, ownership, concurrent
overspending, authenticated endpoint, desktop-client, and credits-display tests.

## Run the complete offline pytest suite

```powershell
python -m pytest -q --ignore=debug --ignore=test_calendar_api.py --ignore=test_read_endpoints.py --ignore=test_upcoming_events.py
```

Runs the repository's offline tests while excluding legacy live Neptun collectors and the generated
debug-artifact directory. It does not intentionally contact external services.

## Reset the local development database

Stop the backend first, then run:

```powershell
python -m backend.admin reset-dev-db --yes
```

Deletes the configured file-backed SQLite development database. The command refuses to run without
`--yes`, refuses in-memory databases and non-SQLite database URLs, and does not remove desktop
credentials. The schema is recreated the next time the backend starts.

For an existing Phase 3 development database, normal Phase 4 startup uses SQLAlchemy `create_all` to
add the credit tables without deleting identity/device data. The reset command is only for disposable
local data. Hosted deployment requires PostgreSQL and formal Alembic migrations.

To reset a specifically named development database:

```powershell
python -m backend.admin --database-url sqlite:///./backend/my_dev.db reset-dev-db --yes
```

## Show administration help

```powershell
python -m backend.admin --help
python -m backend.admin create-invite --help
python -m backend.admin add-credits --help
python -m backend.admin reserve-credits --help
python -m backend.admin settle-reservation --help
```

Displays the available administration subcommands or the arguments accepted by a particular
subcommand.

## Configure Phase 5A backend transcription

```powershell
$env:OPENAI_API_KEY = 'backend-only-secret'
$env:UNIVERSITY_COPILOT_TRANSCRIPTION_CREDITS_PER_MINUTE = '10'
$env:UNIVERSITY_COPILOT_TRANSCRIPTION_PRICING_VERSION = 'pilot-v1'
```

These values enable backend-owned lecture transcription and define its integer-credit price. The
API key must be set only in the backend process. Pricing defaults to zero and keeps transcription
unavailable until a pilot price is chosen deliberately.

```powershell
$env:UNIVERSITY_COPILOT_BACKEND_TRANSCRIPTION_ENABLED = '1'
```

Set this in the desktop process after activating its backend device. It makes Materials upload each
existing 90-second pipeline window to the backend. It does not move Plan or reasoning calls.

Optional backend tuning variables are:

```powershell
$env:UNIVERSITY_COPILOT_TRANSCRIPTION_MODEL = 'gpt-transcribe'
$env:UNIVERSITY_COPILOT_TRANSCRIPTION_TIMEOUT = '120'
$env:UNIVERSITY_COPILOT_TRANSCRIPTION_MAX_UPLOAD_BYTES = '12582912'
$env:UNIVERSITY_COPILOT_TRANSCRIPTION_RESERVATION_BUFFER_BPS = '12000'
$env:UNIVERSITY_COPILOT_TRANSCRIPTION_PROVIDER_MICRODOLLARS_PER_MINUTE = '0'
$env:UNIVERSITY_COPILOT_TRANSCRIPTION_RESERVATION_HOURS = '2'
$env:UNIVERSITY_COPILOT_BACKEND_FFPROBE = 'C:\path\to\ffprobe.exe'
```

They select the provider model, request/upload limits, conservative reservation buffer, internal
provider-cost basis, expiry window for unresolved reservations, and an optional audio-inspector
path. Do not place the provider key or a real device token in command history.

## Run the Phase 5A offline check

```powershell
python backend_phase5a_transcription_check.py
```

Runs fixture-only tests with a fake provider. It verifies authentication, job ownership, temporary
upload cleanup, reservation and settlement, failure handling, idempotency, sanitization, and the
desktop adapter without contacting OpenAI, Neptun, Moodle, or ChatGPT.

## Optional live transcription smoke check

```powershell
$env:UNIVERSITY_COPILOT_RUN_LIVE_TRANSCRIPTION = '1'
$env:UNIVERSITY_COPILOT_LIVE_AUDIO_FIXTURE = 'C:\path\to\tiny-test-audio.mp3'
python backend_phase5a_live_smoke.py
```

Runs one explicitly opted-in request against the configured backend. It requires an activated
desktop backend credential and a tiny non-sensitive fixture. The script never prints transcript
text and is excluded from the normal test suite.

## Development-only direct transcription compatibility

```powershell
$env:UNIVERSITY_COPILOT_BUILD_MODE = 'development'
$env:UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION = '1'
```

Temporarily re-enables the former desktop-direct transcription path for development comparison.
Both variables are required. Pilot and production build modes reject this path.
