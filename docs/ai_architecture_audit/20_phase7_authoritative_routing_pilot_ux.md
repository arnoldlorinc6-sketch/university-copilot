# Phase 7: authoritative routing and pilot AI settings

## Production execution boundary

`AIRouter` is now the provider-selection authority. The UI-free
`ai_runtime.execution.ExecutionSession` obtains local settings and availability,
asks the router for each real execution, and invokes only its selected adapter.
`companion.ai.execution` re-exports this boundary for desktop callers. The
lecture package imports the UI-free runtime rather than the desktop application;
its standalone boundary test remains intact. No model or university action runs
on an application startup or static availability check.

Production lecture construction and default text/visual/transcription adapters
enter this boundary. Plan uses its routed Agents model. Injected adapters remain
explicit offline/developer seams. Historical selection environment variables no
longer decide production providers. The central router has no write authority.

## Exact routing policy

| Context | Selected execution |
|---|---|
| Valid cached stage | No provider or credit call |
| Uncached transcription, either mode | Copilot backend, if configured and connected |
| Hybrid text/visual, ChatGPT ready | Local ChatGPT |
| Hybrid text/visual, ChatGPT usage limit/outage/timeout, fallback OFF | Stop; explain AI settings |
| Same eligible failure, fallback ON | Copilot backend, if capable and credits available |
| Hybrid, ChatGPT disconnected/reauthentication needed/ineligible | Reconnect or explicitly choose API-only; no automatic paid fallback |
| Hybrid, supported capability temporarily unavailable | Backend only with fallback consent |
| API-only text/visual | Copilot backend; no ChatGPT connection required |
| Plan, hybrid and ChatGPT ready | Local ChatGPT Agents/tool loop |
| Plan, API-only or ChatGPT failover | Explicitly unsupported; no backend tool-session endpoint exists |
| No usable providers for an uncached stage | Stop with setup/unavailable message |
| API selected, empty credit balance | Stop before the task/provider call |
| API reservation rejects insufficient positive balance | Backend stops authoritatively; no local API retry |

Hybrid is the default settings mode. API-only is a deliberate selection in AI
settings, not an inference from a broken/disconnected ChatGPT account. This avoids
turning an absent ChatGPT credential into silent paid reasoning. Transcription
is required API use, not reasoning fallback. Its selection is independent of the
fallback preference. ChatGPT remains unsupported for audio transcription.

## Failure eligibility

| Failure | Paid fallback with stored consent |
|---|---|
| Usage/rate/allowance limit | Eligible |
| Temporary provider/network unavailability | Eligible |
| Network timeout | Eligible for these read-only inference requests |
| Temporarily unavailable supported capability | Eligible |
| Auth required, refresh failure, account/app ineligibility | No; reconnect or explicitly select API-only |
| Unsupported model/request/capability or HTTP 400 | No; may be a configuration/programming defect |
| Invalid local input, schema/malformed output | No |
| Cancellation, university read failure, invalid tool state | No |
| Security/unknown failure | No |
| Post-action/ambiguous consequential work | Never replay |

The detailed `FailureKind` is retained while Phase 2's smaller routing failure
vocabulary remains compatible. The router itself rejects disallowed failure
classes; the runtime additionally prevents non-provider/local failures from
entering paid execution. Phase 2/6 characterization checks were updated for the
intentionally stricter Phase 7 outcome: auth/ineligibility/unsupported errors are
unavailable rather than suggesting that fallback consent alone fixes them.

ChatGPT transport retries are disabled for routed execution: an eligible failure
causes at most one backend invocation for the current request. Observed eligible
failures are remembered per reasoning stage within a session, so later chunks
do not repeatedly hit an already-limited ChatGPT route. Visual reasoning remains
independently selected. A new task/session can try ChatGPT again.

The existing backend adapter retains its canonical content-based idempotency
key, bounded task schema, model/effort and image content identity. Fallback does
not invent a new request identity. Backend job deduplication and reservations
remain the financial authority; Phase 4/5 checks still verify no double charge.

## Consent and local settings

Non-secret preferences live at:

`~/.university_copilot/ai_settings.json`

```json
{"mode": "hybrid", "paid_fallback": false}
```

The two modes are `hybrid` and `api_only`. The fallback toggle defaults OFF.
Enabling it requires the user's checkbox action plus a confirmation explaining
that Copilot Credits can be consumed. It remains enabled across restarts until
disabled. Normal jobs re-read stored fallback consent at execution boundaries,
so turning it off prevents subsequent paid fallback; an already in-flight call
cannot be undone. Mode is captured for the task; mode changes apply to the next
task. Explicit injected/live-smoke settings are scoped to that test and never
rewrite preferences.

Writes are atomic. Missing, corrupt or extra-field settings fail closed to
hybrid/fallback OFF. Save errors restore displayed prior preferences and show a
safe message. No tokens or API keys are written to this JSON file.

## Pilot AI setup UX

The header's **AI settings** action opens one optional area containing:

- ChatGPT local connection state, supported capabilities, Connect/Reconnect and
  Disconnect. OAuth runs on a worker using the unchanged auth implementation.
- Hybrid versus API-only mode, including the current API-only Plan limitation.
- The persistent paid fallback toggle and explicit cost explanation.
- Existing backend device pairing/invite and disconnect controls.
- **Refresh Copilot API status and credits**, verifying device identity, reading
  configured text/visual/transcription capabilities and showing available,
  reserved and posted Copilot Credits as read-only labels.

No desktop API-key field exists. Plan's Set up AI and Materials' Set up AI open
this same area. Missing AI never forces a setup dialog at startup. Keepalive,
Register, Academic, Materials discovery/download and login remain independent.
Unavailable Plan actions, including approval and Save controls, are disabled.

Static rendering inspects local auth/expiry and recent backend observations; it
does not create HTTP clients, refresh OAuth or spend model allowance. Backend
capability observations require verified device identity plus fresh health data
(the existing five-minute TTL). Users can explicitly refresh the AI settings
area. At execution, a worker can refresh missing backend capability observations
without inference spending. A configured health capability is not proof that the
backend's OpenAI authentication will succeed; only actual execution proves that.

## Credit-aware execution and messages

Before API execution, a worker reads the backend balance. Zero credits stop
execution with **Not enough Copilot Credits to complete this task.** Positive
balance is only an optimistic UX check: the server calculates/reserves the
actual charge and can still reject insufficient credits. No paid task is retried
on rejection and no desktop direct API is used. This phase does not change
pricing, reservations, settlement, payments or credit top-ups.

Lecture progress identifies **ChatGPT**, **Copilot API (uses Copilot Credits)**,
or **authorized fallback** as routes are selected. Valid cache reuse is labeled
as cached. ChatGPT reasoning never implies a Copilot Credit deduction. The
settings area can refresh the authoritative balance after a job.

Auth errors request reconnect/API-only selection; missing providers request AI
setup; outages request connection refresh; fallback OFF points to the explicit
preference. Plan reports its unsupported API route instead of a generic model
error. Messages contain no raw provider bodies, prompt/response text or tokens.

## Plan safety and scope limit

The existing Agent, instructions, six read-only function tools, 20-turn Runner,
conversation history, context checks, subject-name formatting, cancellation and
Plan-to-Register handoff remain intact. Routing wraps individual reasoning turns,
not the Runner or tools. There is no outer conversation replay or action retry.
Approval, Save and consequential Register operations remain user/UI/executor
actions outside model tools.

The backend currently implements four bounded lecture reasoning tasks, not
arbitrary Agents tool sessions. API-only Plan and paid Plan failover are therefore
explicitly unsupported, including after a successful read tool turn. A future
backend agent-session design must preserve read-only tools and idempotent paid
reasoning without moving university credentials server-side. The brief explicitly
permits this capability limit; it is not presented as available in production.

## Lecture stages and cache/resume

Transcription, alignment, selective visual review, notes and citation repair
execute only through routed adapters. Alignment, notes and repair share the
text capability while each actual call is selected independently. Visual calls
use the visual capability. No up-front ChatGPT preflight blocks API-only or
cached jobs. Existing prompts, schemas, model configuration, multimodal payloads,
batch/window construction and deterministic annotation are unchanged.

Cache/fingerprint validation remains in the existing lecture pipeline, before a
provider call. The routed reasoning adapter preserves the logical `chatgpt_plan`
workflow cache identity so existing production ChatGPT artifacts and resumed
chunks survive the routing switch and fallback. Actual funding/provider usage
is recorded separately in usage metadata. Switching funding source does not
change identical task inputs. Historical backend development cache directories
are not migrated; their server-side request idempotency remains intact.

Materials can optimistically enable a fully cached job from existing artifact
files. This is not financial or cache authority: the pipeline checks exact
fingerprints. A stale cache requires a real route and fails clearly if none is
available. Verified cached stages perform no auth/health/credit/model requests.
Tests rerun completed mixed/API-only pipelines after removing all providers and
assert zero new calls and identical notes for annotation.

## Development compatibility and privacy

Normal execution ignores `UNIVERSITY_COPILOT_PLAN_PROVIDER`, backend reasoning/
transcription selector flags and direct API/fallback configuration. Local API
keys do not make production availability appear ready. Desktop Plan no longer
constructs an API-key client. Plan uses the application's ChatGPT model default
(the same default as lecture reasoning), with an optional `chatgpt_model` override
in local `planner_settings.json`. It no longer reads the Research Assistant API
model or key. AI settings displays the selected Plan model.

Explicitly named `build_development_reasoning_provider`,
`configured_development_transcriber` and `_detect_development_registry` retain
older developer characterization paths. They are not called by product factories.
Direct reasoning still requires development mode plus explicit direct opt-in.
These compatibility factories are removal candidates after backend tool-session
support and migration of remaining developer scripts. Legacy CLI provider and
fallback selectors do not override stored consent; model selection remains a
request configuration subject to account/backend support.

ChatGPT access/refresh/ID tokens remain in the existing local Credential Manager
target and go only to OpenAI. Backend requests use only the separate backend
device token; the OpenAI API key belongs to the server. University credentials,
sessions and TOTP stay local. Backend retention remains the bounded metadata/
result behavior established in Phase 5. No new financial/content persistence is
introduced by routing.

Safe diagnostics record task, provider, reason, billing domain, fallback,
classified failure and cache bypass. They never log prompts, transcript/lecture
contents, tool arguments/results, tokens, API keys or university credentials.

## Offline and optional live checks

```powershell
.\.venv\Scripts\python.exe -B ai_routing_phase7_check.py
.\.venv\Scripts\python.exe -B -m pytest -q tests lecture_note_pipeline/tests
.\.venv\Scripts\python.exe -B planning_check.py
```

Default checks block external HTTP, isolate preferences and fake secure stores,
auth, backend and ChatGPT execution. Coverage includes all failure classes,
default-off consent, explicit enable/reject/disable and persistence, revocation,
zero credits, backend reservation rejection, unchanged idempotency, independent
visual routing, mixed/API-only complete lecture/cache flows, exact notes
equivalence, real Agents tool dispatch/history, unchanged approval state and no
read/action replay after failure. Existing regression suites cover the ledger,
security boundaries, annotation, Materials, Plan/Register, Academic, login/TOTP
and UI/startup behavior.

No live requests are part of default tests. The new live script uses one tiny
bounded lecture request or synthetic read-only Plan tool. It does not change
stored preferences and it does not exhaust ChatGPT allowance intentionally.

```powershell
$py = '.\.venv\Scripts\python.exe'
$model = 'gpt-5.6-sol' # use the exact account/backend-supported configured model
$env:UNIVERSITY_COPILOT_RUN_LIVE_ROUTING = '1'

# Local ChatGPT-first lecture alignment; optional --image <small PNG> for visual.
& $py -B ai_routing_phase7_live_smoke.py chatgpt --model $model

# Fully synthetic limit with fallback OFF: no real provider execution.
& $py -B ai_routing_phase7_live_smoke.py simulate-off --model $model

# Local ChatGPT through the authoritative Plan model; only a synthetic read tool.
& $py -B ai_routing_phase7_live_smoke.py plan --model $model

# Explicitly authorize a small real backend charge for these two tests only.
# Backend must be running, paired, configured for reasoning, and funded.
$env:UNIVERSITY_COPILOT_RUN_PAID_ROUTING = '1'
& $py -B ai_routing_phase7_live_smoke.py api-only --model $model
& $py -B ai_routing_phase7_live_smoke.py fallback --model $model

Remove-Item Env:UNIVERSITY_COPILOT_RUN_PAID_ROUTING
Remove-Item Env:UNIVERSITY_COPILOT_RUN_LIVE_ROUTING
```

The controlled fallback substitutes a synthetic usage-limit error for ChatGPT,
then exercises real backend identity/capability/credit checks and reasoning.
Canonical idempotency can return a previously completed identical smoke request
without another provider charge. No live check was executed during implementation.

## Files and deferred work

Execution/contracts: `ai_runtime/__init__.py`, `ai_runtime/execution.py`,
`ai_contracts/execution.py`, `companion/ai/{execution,routing,settings,availability}.py`.
Product/UI integration: `planner/{runtime,controller}.py`,
`materials/lecture_notes.py`, `companion/{ai_dialog,backend_dialog,window,plan_view,materials_view,backend_transcription}.py`,
`lecture_note_pipeline/{pipeline,providers,alignment,notes,transcription}.py`.
Checks: `tests/test_ai_routing_phase7.py`, `tests/test_ai_settings_phase7.py`,
`tests/conftest.py`, `ai_routing_phase7_check.py`, `ai_routing_phase7_live_smoke.py`;
prior Phase 2/5/6 and Plan checks updated where the intentional policy or explicit
development seam changed. Runbooks: this report, audit index and relevant READMEs.
Unrelated existing worktree changes were retained.

Known limits: API-only Plan/failover unavailable; no automatic migration of old
backend development caches; static backend observations expire and can require
Refresh in AI settings; an in-flight API request cannot be revoked after consent
is disabled. Explicit Plan model overrides must be available to the connected
ChatGPT account. Backend reasoning also requires
the server configuration/pricing described in the [Phase 5B runbook](18_phase5b_backend_reasoning.md).
Account/model compatibility still needs explicit live validation.

There is **no silent paid fallback**. Phase 8 remains hosting/HTTPS,
PostgreSQL/Alembic, packaging/installer, clean-machine and QtWebEngine/GLES/zxing
validation, FFmpeg/Edge prerequisites, secure deployment and updates. Phase 9
remains payments/invoicing/commercial accounts. None is implemented here.

## Recorded validation

- Combined default suite: **298 passed, 14 subtests passed**.
- Phase 7 offline checkpoint: **168 passed, 14 subtests passed**.
- Plan standalone suite: **37 passed**; Materials lecture-note suite: **19 passed**.
- Phase 1, Phase 2 (with stricter Phase 7 failure expectations), backend Phase
  3/3 UI/4/5A/5B, Register, Academic, UI smoke/redesign, startup auth, synced
  login, login integration, all TOTP checks and Materials discovery/download
  standalone suites passed.
- `pip check` passed. Plan instruction literal and OAuth implementation are
  unchanged. Two existing upstream Starlette/httpx/anyio warnings remain.
- Live and paid execution checks were not run during implementation.

### Plan model follow-up

Live UI testing exposed a configuration mismatch: Plan was reading `gpt-5.5`
from the external Research Assistant API configuration, while the working
ChatGPT lecture and tool-loop smokes used `gpt-5.6-sol`. The generic nonfallback
message hid unsupported-model errors along with other noneligible categories.
Plan now owns its ChatGPT model setting; the external project's configuration is
unchanged. Missing legacy folder settings no longer prevent ChatGPT planning.
Nonfallback errors report a fixed safe failure category and category-specific
guidance without surfacing raw provider content or authorizing API fallback.
Regression tests cover legacy-model independence, explicit overrides, invalid
settings and safe error categories. Model availability remains checked at runtime;
this local mismatch alone does not prove the exact error returned by the live call.
