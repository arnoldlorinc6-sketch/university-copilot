# Phase 5A: backend-owned lecture transcription

Phase 5A moves only the lecture pipeline's audio transcription call behind the authenticated
University Copilot backend. Plan, text reasoning, visual reasoning, ChatGPT-plan access, Neptun,
Moodle, downloaded materials, and every downstream transcript/alignment/note schema remain in their
existing locations.

For the backend transcription route, `OPENAI_API_KEY` is read by the backend process and passed to its provider
adapter. It is absent from every HTTP response and desktop configuration. The desktop authenticates
with its opaque University Copilot device credential, which is a product identity and is unrelated
to Neptun or Moodle.

## Boundary and data flow

The desktop continues to inspect and split recordings into the established 90-second overlapping
windows. `BackendTranscriber` uploads one generated window to `POST /transcriptions` using the
opaque backend device token. The backend validates type and size, writes a server-named temporary
file, independently inspects its duration, reserves Copilot Credits, and only then invokes the
transcription provider. The returned text is mapped into the existing `(text, usage)` adapter
contract, so alignment, note extraction, annotation, caching, and resume behavior are unchanged.

The backend deletes temporary audio in a `finally` block. It retains job ownership and state, input
hash/size/duration, prompt hash, model/language, sanitized failure category, provider request ID,
normalized usage, pricing snapshot, reservation link, and successful transcript needed for
idempotent replay. It does not retain raw audio, prompts, API keys, device tokens, university
credentials, cookies, or raw provider error bodies.

Successful usage stores the provider's bounded scalar usage fields, provider request ID, inspected
duration, effective model, pricing version, integer credit charge, buffered reservation amount, and
internal provider-cost estimate. Safe structured logs contain the opaque user/job/reservation IDs,
model, state transition, settlement amount, and failure category. They exclude audio, transcript
text, prompts, credentials, tokens, and raw provider errors.

## Credits, pricing, and uncertain outcomes

Pricing lives in `backend/app/transcription_pricing.py` and uses integer arithmetic. Consumer credit
pricing is disabled by default: both `OPENAI_API_KEY` and a positive
`UNIVERSITY_COPILOT_TRANSCRIPTION_CREDITS_PER_MINUTE` are required before health reports the
capability available. A conservative buffered amount is reserved before provider execution.
Success settles the actual amount and releases unused capacity. A conclusive provider rejection
releases the full reservation.

Timeouts, network failures, and server failures have an ambiguous provider outcome. They are never
blindly retried. The job becomes `failed` with `provider_outcome_unknown`, while its bounded,
expiring reservation remains active for administrator reconciliation. The client idempotency key
is based on audio content and effective parameters; an exact replay returns the same job and a
conflicting replay is rejected.

## Compatibility switch

Backend transcription is selected explicitly with
`UNIVERSITY_COPILOT_BACKEND_TRANSCRIPTION_ENABLED=1` and requires a backend device credential.
It never falls back to the local API on failure. The direct desktop provider is
available by default in development with the existing local API configuration,
restoring the previous Materials workflow independently of backend testing.
`UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION=0` disables it explicitly. Pilot and
production modes cannot use that direct path. Other AI execution paths are unchanged.

## Schema and deployment

Phase 5A adds `transcription_job_details` as a one-to-one extension of the existing `jobs` table.
This preserves Phase 3 identity/jobs and Phase 4 credit rows because local startup uses
`create_all` to add the new table without rewriting existing tables. This remains acceptable only
for disposable local development. Alembic is still deferred; a hosted pilot must add and validate a
formal migration against PostgreSQL before deployment. The hosted pilot must use HTTPS and must not
enable the direct compatibility path.

## Deferred scope

Phase 5B will move API text reasoning, structured-output reasoning, visual fallback, and their usage
metering behind the backend. ChatGPT execution and the ChatGPT-first reasoning policy remain for
later phases. Phase 5A adds no payment flow or payment UI.

## Validation

`python backend_phase5a_transcription_check.py` uses fixture audio and a fake provider. It verifies
success, reservation/settlement, insufficient balance, conclusive and ambiguous failures,
idempotency/conflict handling, ownership, sanitization, cleanup, and the desktop adapter. The live
smoke script is separate and refuses to run unless
`UNIVERSITY_COPILOT_RUN_LIVE_TRANSCRIPTION=1` and a tiny fixture path are explicitly supplied.
