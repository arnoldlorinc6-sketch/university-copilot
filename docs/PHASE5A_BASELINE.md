# Reproducible Phase 5A checkpoint

Run all commands from the repository root with Python 3.12 and the project's
virtual environment. No secret, local database, recording, or generated transcript
is required in source control.

## Runtime and test installation

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip check
```

For runtime-only installations, use `requirements.txt` for the desktop and
`requirements-backend.txt` for the backend. `requirements-dev.txt` includes both
plus pytest. PyMuPDF supplies PDF extraction, rendering, and annotation. Playwright
is included through `requirements-kaltura.txt` for Kaltura recording downloads;
discovery alone does not prove download dependencies are installed.
The cryptography range includes the installed/tested 50.0.1 JWT-verification
runtime, rather than requiring an untested downgrade during reinstall.

Microsoft Edge and FFmpeg/FFprobe are external prerequisites, not pip packages.
Playwright uses installed Edge (`channel='msedge'`), so no separate Chromium download
is needed. Materials discovers FFmpeg via `MATERIALS_FFMPEG`/`MATERIALS_FFPROBE`,
PATH, or the existing Gyan FFmpeg WinGet installation. The standalone pipeline
uses its TOML paths, `FFMPEG_PATH`/`FFPROBE_PATH`, PATH, or WinGet. The backend
inspects audio with Mutagen, a WAV reader, or FFprobe; set
`UNIVERSITY_COPILOT_BACKEND_FFPROBE` when discovery is insufficient.
Windows Credential Manager and pywin32 hold separate ChatGPT and backend-device
credentials. Those connections are not created by installing Python packages.

## Backend environment and persistence

Follow [backend setup](../backend/README.md) and copy `backend/.env.example` to
the ignored `backend/.env`. Fill in the real backend key locally. Start with:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:create_app --factory --env-file backend/.env --host 127.0.0.1 --port 8000
```

Required for transcription: `OPENAI_API_KEY` and positive
`UNIVERSITY_COPILOT_TRANSCRIPTION_CREDITS_PER_MINUTE`. Set a recognizable
`UNIVERSITY_COPILOT_TRANSCRIPTION_PRICING_VERSION` for auditing. The default rate
without configuration is zero (disabled). The default model is `gpt-transcribe`.
`GET /health` reporting `transcription_available=true` proves only configuration,
not provider authentication, billing, or model access.

The settings loader is intentionally environment-only. Uvicorn `--env-file` is
what loads the file; inherited shell values win. Remove a stale shell key before
using the file. Restart Uvicorn after changes. Use the same file-backed database
URL and repository working directory for Uvicorn and admin commands. Export any
custom URL in the admin shell as well: Uvicorn does not export its env file into
other processes. Normal restarts preserve balances and jobs; never reset the
database to retry a failed transcription.

## Explicit paid smoke test

In a second shell, connect the desktop device through Pilot backend, verify its
identity, and fund that user with the existing admin CLI if needed. Use a disposable
5–15-second Hungarian speech clip. No API key is needed in this shell:

```powershell
$env:UNIVERSITY_COPILOT_BACKEND_URL = 'http://127.0.0.1:8000'
$env:UNIVERSITY_COPILOT_RUN_LIVE_TRANSCRIPTION = '1'
$env:UNIVERSITY_COPILOT_LIVE_AUDIO_FIXTURE = 'C:\path\to\short-hungarian-clip.wav'
.\.venv\Scripts\python.exe -B backend_phase5a_live_smoke.py
```

The script has no command-line flags. It prints success, not transcript text.
Inspect jobs via authenticated `GET /jobs`; check the transcript, completed state,
provider request ID, usage, and pricing. With the correct user UUID, use:

```powershell
.\.venv\Scripts\python.exe -m backend.admin credit-balance --user USER_UUID
.\.venv\Scripts\python.exe -m backend.admin credit-history --user USER_UUID
.\.venv\Scripts\python.exe -m backend.admin credit-reservations --user USER_UUID
```

At 10 credits/minute an exactly 10-second clip costs 2 integer credits and reserves
3 with the default 120% buffer. Settlement releases the unused reservation without
a separate refund ledger entry. Provider-cost metadata defaults to zero unless
an estimate rate is explicitly configured; zero is not evidence of a free API call.
The backend deletes its `uc-transcription-*` temporary audio in a finally block;
the local source file remains. Offline tests assert cleanup on success/failure/replay.

Repeat the exact smoke command/file to verify the same job and unchanged balance.
The key is derived from file bytes: renaming does not create a new request.
Failed jobs are also replayed; after correcting configuration, use a genuinely new
short clip. Do not repeatedly resubmit under new keys after an uncertain provider
outcome: investigate the retained reservation first.

## Materials integration and limits

Start the desktop with `UNIVERSITY_COPILOT_BACKEND_TRANSCRIPTION_ENABLED=1` and a
connected backend device. Select a PDF and short recording without an existing
transcript cache. This creates a separately billable request from the smoke test.
Explicit backend selection never falls back to a local API key. In development,
the previous local API path remains available when backend selection is off;
`UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION=0` disables it. Pilot/production
builds reject that direct transcription path. ChatGPT reasoning stays separate.

The pipeline uses overlapping windows and rounds each charge separately. A long
recording may complete/charge several windows before a later reservation fails.
Check the ledger rather than assuming a failed run charged nothing. Cached
transcripts and backend idempotency prevent repeating completed work unnecessarily.

An annotated PDF with zero notes can be a completed run: inspect `alignment.json`
and `notes.json`. Our short checkpoint clip was unassigned to any slide; all slides
had `no_additional_content`. Alignment quality remains a separate investigation,
not an API connection or PDF-reading failure.

## Offline regression commands

```powershell
.\.venv\Scripts\python.exe -B -m pytest -q tests/test_runtime_baseline.py tests/test_backend_phase5a_transcription.py tests/test_desktop_phase5a_transcription.py lecture_note_pipeline/tests/test_pipeline.py lecture_note_pipeline/tests/test_annotation.py
.\.venv\Scripts\python.exe -B materials_check.py
.\.venv\Scripts\python.exe -B materials_lecture_notes_check.py
.\.venv\Scripts\python.exe -B ai_optional_phase1_check.py
.\.venv\Scripts\python.exe -B ai_capability_phase2_check.py
.\.venv\Scripts\python.exe -B backend_phase3_check.py
.\.venv\Scripts\python.exe -B backend_phase4_credit_check.py
```

These checks use synthetic files, temporary databases, and fake AI providers.
They do not read the real API key, submit paid requests, or modify pilot balances.

## Maintenance verification — 2026-10-29

The combined baseline/backend/desktop/PDF/ChatGPT authentication pytest selection
passed 98 tests and 14 subtests. Materials passed 82 tests with one existing skip;
Materials lecture-note integration passed 19, optional AI passed 9, and capability
routing passed 19. Phase 3 identity and Phase 4 credit checks also passed.
`pip check` reported no broken requirements, and an offline pip dry-run of
`requirements-dev.txt` matched the installed environment without changes.
The secret env-file path is ignored while `backend/.env.example` is trackable.
This verifies declared dependencies against the current environment; a full
fresh-machine installation was not performed. No paid calls or live data changes
were made during this maintenance task. FastAPI/Starlette emitted two upstream
test-client deprecation warnings; they did not cause failures.
