# Phase 5B: backend structured reasoning

## Scope and production preservation

The backend implements the Phase 2 `structured_text_reasoning` and
`structured_visual_reasoning` capabilities. This creates a paid execution option;
it does not make it the default. Current production ChatGPT lecture execution,
Plan's Agents/tool loop, Plan-to-Register, and transcription selection remain.
The ChatGPT-first policy is unchanged. No authoritative hybrid routing, payments,
or automatic paid fallback is activated.

## Request and response contract

Authenticated `POST /reasoning/text` and `POST /reasoning/visual` accept the shared
`ReasoningRequest`. It contains `task_type`, `schema_version` (currently
`lecture-reasoning-v1`), `structured_input`, `idempotency_key` (1–160 characters),
optional `expected_model`, low/medium/high `effort`, and `images`.

The only tasks are `lecture_alignment`, `lecture_notes`,
`lecture_notes_evidence_repair`, and `visual_alignment_fallback`. Each has a typed,
extra-fields-forbidden input and fixed result schema. Images contain only
`media_type` (PNG/JPEG) and `data_base64`; there are no remote image URLs.
Clients cannot provide arbitrary system prompts, schemas, tools, provider headers,
account controls, or API keys. `expected_model` must equal the server stage mapping;
it cannot select an arbitrary provider model. Credential/session dictionary fields
are rejected, including inside nested context. Private values are not echoed in
HTTP validation errors.

Example text request:

```json
{"task_type":"lecture_alignment","schema_version":"lecture-reasoning-v1","idempotency_key":"content-hash","expected_model":"gpt-5.6-sol","effort":"medium","structured_input":{"slides":[{"slide_number":1,"text":"Topic","status":"ok"}],"transcript":[{"segment_id":"seg_1","start_s":0.0,"end_s":10.0,"text":"Lecture speech"}]},"images":[]}
```

Responses use `JobInfo` with a `reasoning` metadata member and explicit
`structured_text_reasoning` / `structured_visual_reasoning` job types. Post-admission
failures return failed jobs with fixed categories. Pre-admission errors use
401/402/409/413/422/503. `GET /jobs` lists only owned jobs; reasoning
`GET /jobs/{id}` is owner-only, including for another user's admin device.
Existing transcription admin access is unchanged.

## Shared schemas and prompts

`ai_contracts` contains UI-free capability identities, lecture response schemas,
the original prompt strings, and request contracts. Original lecture modules
re-export the same classes/strings. Prompts were moved, not rewritten. The backend
imports no desktop, university, or ChatGPT credential modules.

Outputs must pass Pydantic parsing and bounded scope validation. Alignment covers
each supplied segment exactly once within the candidate slides. Visual decisions
retain the candidate/segment scope. Notes retain slide order and legal evidence
IDs/timestamps. Citation repair preserves its existing contract. Established local
pipeline reconciliation and downstream evidence checks still run. Unvalidated
free-form output is never a successful result.

## Backend-only model and limit configuration

Environment variables below use `UNIVERSITY_COPILOT_REASONING_` as their prefix:

| Suffix | Default / purpose |
|---|---|
| `TEXT_MODEL`, `VISUAL_MODEL` | `gpt-5.6-sol`, preserving the existing family |
| `STAGE_MODELS_JSON` | Optional task-to-model overrides; unknown task keys disable config |
| `PRICING_JSON` | Empty; per-model input/cached-input/output credits per million tokens |
| `PRICING_VERSION` | `unconfigured`; explicit version required |
| `TIMEOUT_SECONDS` | 120 |
| `MAX_REQUEST_BYTES` | 3 MiB raw JSON, checked before parsing |
| `MAX_INPUT_BYTES` | 128 KiB normalized text |
| `MAX_INPUT_TOKENS` | 65536 reservation/admission ceiling |
| `MAX_OUTPUT_TOKENS` | 4096, passed to the provider |
| `MAX_IMAGE_COUNT` | 2 |
| `MAX_IMAGE_BYTES` | 1 MiB per image |
| `MAX_IMAGE_PIXELS` | 16 Mi pixels per image |
| `IMAGE_TOKEN_BUDGET` | 8192 per image for admission |
| `RESERVATION_HOURS` | 2 |
| `RESULT_RETENTION_SECONDS` | 86400 |

Every effective model needs a pricing entry. Text readiness requires all three
text task mappings; visual readiness is independent. Missing key, valid prices,
version, or limits disables the capability. `/health` exposes configuration-only
flags without provider calls: it does not verify key/model/billing access.

## Provider execution, authoritative usage, and credit arithmetic

The provider performs one Responses request with server-owned instructions/schema,
`store=False`, an enforced output cap, and `max_retries=0`. No hosted tools or
provider conversation state are enabled. See the [official Responses reference](https://developers.openai.com/api/reference/python/resources/responses/methods/create).

For input I, cached input C, output O, and configured integer per-million rates
Ri/Rc/Ro, charge `ceil(((I-C)*Ri + C*Rc + O*Ro) / 1,000,000)` credits. Zero usage
costs zero. Reasoning tokens are reported separately but already included in O;
they are never counted twice. Image input usage is part of I. No retail or provider
dollar pricing is guessed. Cached rates cannot exceed regular input rates.

Before execution, reserve the configured input ceiling at the regular input rate
plus the output cap at its rate. Admission conservatively budgets UTF-8 text bytes,
schema/instruction bytes, wrapper overhead, and image allowances. This is not a
provider tokenizer or a model-independent image-token guarantee. Authoritative
usage beyond any admitted token/credit ceiling requires reconciliation, never an
over-settlement or automatic rerun. Large configured ceilings can reserve much
more than the final charge of a tiny request.

The existing Phase 4 reservation/settlement/release primitives remain authoritative.
Reservation and running job commit before the provider call. Snapshot metadata
captures model, rates, pricing version, ceilings, reservation, actual charge, and
settlement. Usage stores input/cached/output/reasoning/total tokens and optional
provider image-token counts; job details also record image count, configured and
reported provider models, request ID, latency, zero retries, timestamps, and failures.

## Failure and retry semantics

| Outcome | Financial behavior |
|---|---|
| Invalid contract/image/config or insufficient credits before admission | No provider call/charge |
| Known local failure before sending or conclusive nonbillable rejection | Release reservation, charge zero |
| Valid output and bounded valid usage | Settle actual charge, free unused capacity |
| Malformed/incomplete/out-of-scope output after billable success | Fail functionally, settle known usage |
| Timeout/network/unknown outcome | Fail, keep expiring reservation, no automatic retry |
| Missing/inconsistent usage or usage beyond bounds | Fail, retain reservation for reconciliation |

Provider outcome classes are shared with/re-exported by the Phase 5A provider;
transcription behavior is unchanged. Safe logs include only opaque job/user IDs,
model/status/reservation/settlement/failure category. They contain no raw exceptions,
prompts, outputs, transcripts, images, or credentials.

A restart can leave running jobs and active reservations, as in Phase 5A. It never
resubmits them. Administrators must establish provider outcomes and use the existing
settle/release commands. Expiration affects available balance; it is not proof of
nonbillable work. Never bypass uncertainty with a new idempotency key.

## Idempotency, concurrency, and retention

The unique key is `(user_id, idempotency_key)`. Fingerprints cover normalized task,
input, schema/version, exact prompt, effective model, effort, output cap, and image
content hashes. Filenames/paths are irrelevant. Identical running/completed/failed
requests return the existing job. Conflicting reuse returns 409. Reservation locks
and uniqueness prevent concurrent duplicate paid execution.

Inputs, prompts, images, and malformed outputs are not persisted. Pillow checks
bounded PNG/JPEG format and dimensions. Image bytes stay in memory; no visual temp
files are created, and references are dropped after execution. Only validated
structured results are stored for retrieval/replay, with a configurable default
24-hour TTL. Expired results are deleted on owner retrieval/replay or via:

```powershell
python -m backend.admin purge-reasoning-results
```

Schedule this purge before hosting. There is no background retention daemon;
expiration alone does not physically delete idle results. Billing metadata and
idempotency tombstones remain, so expired results cannot trigger paid reruns.

## Desktop compatibility and development switches

`BackendReasoningProvider.request` / `.request_visual` match the existing lecture
interfaces and return `(Pydantic result, usage)`. They verify exact task prompt/schema,
generate content-based keys, authenticate with the device credential, revalidate
results, and attach backend job/pricing metadata to the current usage shape.
Credit/config/network errors are sanitized and never invoke a local paid fallback.

`backend_reasoning_for_development()` requires both development mode and
`UNIVERSITY_COPILOT_BACKEND_REASONING_ENABLED=1`. Inject it explicitly into a
development `LectureNotePipeline`, or use the smoke script. This flag alone does
not change Materials' production provider selection. Production ChatGPT caches
are not invalidated; provider identity separates explicitly selected backend runs.
No transcript/slide schema or cache fingerprint policy was changed. Annotation
and resume interfaces remain the same.

The old lecture direct API provider/fallback requires
`UNIVERSITY_COPILOT_ALLOW_DIRECT_REASONING=1` and development mode through the
provider builder. This is compatibility only, never a fallback from the new adapter.
Retire it when Phase 6/7 activates shared routing and key isolation.

Plan is intentionally unchanged: it remains local AsyncOpenAI/Agents Runner with
read-only tools, history, bounded turns, and local schedule validation. Its existing
desktop-key execution is a known remaining compatibility path under the explicit
Plan-preservation requirement. A single structured lecture call cannot represent
its tool loop. Phase 6/7 needs a turn/tool-result transport, local tool execution
adapter, and per-turn idempotency/credit boundaries. No Plan university session or
context is sent to these endpoints in Phase 5B.

## Capability observations

`BackendClient.refresh_capabilities()` verifies identity and reads health; the
pilot dialog's Test identity also refreshes health. An in-memory cache uses backend
URL/device-credential hash, expires after five minutes, and invalidates on 401.
Rendering availability makes no HTTP/provider calls. The registry incorporates
observed backend reasoning only in explicit development adapter mode. This is
not activation of production routing; connected/capable ChatGPT still wins policy.

## Schema/migration boundary

The additive `reasoning_job_details` table references existing jobs/users/reservations.
Phase 3/4/5A tables/data are not rewritten. Local `create_all` remains a local-only
mechanism. Before hosted deployment, Alembic baselines and an additive PostgreSQL
migration are mandatory; do not host this using `create_all`. Existing SQLite writer
serialization and PostgreSQL user locks remain the financial concurrency mechanism.

## Offline and optional paid validation

`python backend_phase5b_reasoning_check.py` runs fake-provider reasoning/adapter,
Phase 5A, and runtime baseline checks. New Phase 5B tests prohibit external HTTP.
They cover ownership, reservation timing, configuration/credit boundaries, usage,
malformed billable output, uncertain outcomes, input/image limits, no visual temp
files, conflicts, concurrent running replay, restart persistence, retention,
adapter/schema compatibility, development switches, and ChatGPT preference.

No live reasoning request was performed during implementation. For optional paid
checks, configure backend prices/version explicitly, start Uvicorn with its env
file, connect/fund a test device, and record its balance. In a separate shell:

```powershell
$env:UNIVERSITY_COPILOT_BUILD_MODE = 'development'
$env:UNIVERSITY_COPILOT_BACKEND_REASONING_ENABLED = '1'
$env:UNIVERSITY_COPILOT_RUN_LIVE_REASONING = '1'
python backend_phase5b_live_smoke.py
```

For visual checking, use a tiny disposable slide image depicting reaction speed
and temperature:

```powershell
$env:UNIVERSITY_COPILOT_LIVE_REASONING_VISUAL = '1'
$env:UNIVERSITY_COPILOT_LIVE_REASONING_IMAGE = 'C:\path\to\tiny-slide.png'
python backend_phase5b_live_smoke.py
```

Set `UNIVERSITY_COPILOT_LIVE_REASONING_EXPECTED_MODEL` if the server model was
deliberately changed. Distinct requests are billable. Neither script needs the
backend key in the desktop shell. Output contains only completion/job ID. Verify
job/result/usage and ledger, then repeat identical content/config to verify replay.
Changing effective model/output limits can conflict with an existing client key.

## Deferred Phase 6/7

Wrap existing ChatGPT execution in shared provider contracts, bridge Plan's tool
turns, activate authoritative ChatGPT-first routing, add API-only/fallback account
UX and explicit paid authorization, and retire desktop-key compatibility. Hosting,
PostgreSQL/Alembic deployment, installer/clean-machine validation, and payments
remain later phases. Alignment quality of the previous unassigned short clip is
separate from these backend capabilities.

## Implementation file inventory

New shared contracts:
`ai_contracts/__init__.py`, `capabilities.py`, `lecture.py`, `lecture_prompts.py`,
and `reasoning.py`.

New backend modules under `backend/app/`:
`ai_jobs.py`, `reasoning.py`, `reasoning_config.py`, `reasoning_http.py`,
`reasoning_pricing.py`, `reasoning_provider.py`, and `routes/reasoning.py`.
Updated integration modules: `config.py`, `main.py`, `models.py`, `schemas.py`,
`transcription_provider.py`, `routes/health.py`, and `routes/jobs.py`.
Backend administration/configuration/docs: `backend/admin.py`,
`backend/.env.example`, and `backend/README.md`.

New desktop modules: `companion/backend_reasoning.py`, `backend_capabilities.py`.
Updated: `backend_client.py`, `backend_dialog.py`, `ai/availability.py`,
and `ai/capabilities.py`. The capability import location remains compatible.

Lecture integration/re-exports: `lecture_note_pipeline/alignment.py`, `notes.py`,
`models.py`, `providers.py`, and `README.md`. `planner/runtime.py` is unchanged.

New tests: `tests/test_backend_phase5b_reasoning.py`,
`test_desktop_phase5b_reasoning.py`, and the offline HTTP fixture in `conftest.py`.
Updated: `test_runtime_baseline.py`, `test_backend_phase3.py`, and
`test_desktop_backend_phase3.py` (health additions and actual import-boundary checks).
Entry points: `backend_phase5b_reasoning_check.py`, `backend_phase5b_live_smoke.py`.
Other updates: `requirements-backend.txt` (Pillow), root `README.md`,
`docs/ai_architecture_audit/README.md`, and this guide.

## Verification record — 2026-10-29

The full `tests` plus `lecture_note_pipeline/tests` run passed 211 tests and 14
subtests. Later focused checks added explicit key-repr privacy, memory-only visual
cleanup, additive pre-5B schema preservation, and end-to-end notes/citation repair
coverage. The final `backend_phase5b_reasoning_check.py` checkpoint passed all
100 tests, including those additions and Phase 5A/runtime regressions.
Plan/Register/Academic/UI/login/TOTP standalone regressions all passed,
as did Phase 1/2 AI checks, Phase 3 identity/UI, Phase 4 credits, Materials and
lecture-note integration. Materials retains one pre-existing skipped test.
The original prompt strings compare exactly with their pre-5B git versions.
Source compilation, `pip check`, and an offline dependency dry-run passed.
Two upstream Starlette/httpx/anyio deprecation warnings remain non-failing.
No paid reasoning calls, production rerouting, or live database/credit mutations
were performed. Full clean-machine installation and hosted/PostgreSQL migration
validation remain Phase 8 work.
