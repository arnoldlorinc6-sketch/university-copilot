# Phase 6: local ChatGPT execution integration

## Verified starting architecture

Reviewed Phase 0's `04_chatgpt_integration.md`, Phase 2's contracts, and current
`chatgpt_auth.py`, `providers.py`, lecture alignment/notes, Materials connection,
Plan runtime/controller, availability and registry code before integration.

Materials and the lecture CLI authenticate through `ChatGPTPlanAuth.authenticate`.
OAuth uses the existing dynamic public client registration, loopback callback,
PKCE, state/nonce, ID-token validation and scopes, including
`chatgpt.tokens.use.direct`. Client identity, scopes, registration metadata,
refresh logic and the Windows Credential Manager target
`UniversityCopilot/LectureNotePipeline/ChatGPTPlan` are unchanged. Tokens within
60 seconds of expiry refresh locally and refreshed subjects must match.
Materials already preflights noninteractive auth. Static detection previously
tested only whether credentials existed, without validating expiry/scope.

The existing lecture transport queries the account model catalog, requires its
configured model (no substitution), sends streaming Responses requests with
`store:false`, and consumes SSE internally through `response.completed`.
Structured calls use strict JSON Schema. Visual calls add the existing base64
PNG content item. Retry counts/backoff and retryable statuses remain bounded as
before. Text stages include chunk alignment, notes, and evidence citation repair;
visual alignment remains selective. Cache fingerprints include the unchanged
provider name and prompts. No pipeline reconciliation/resume code changed.

Plan previously constructed an API-key `AsyncOpenAI`/`OpenAIResponsesModel`, then
used the Agents `Runner` with six read-only function tools. Its tool orchestration
was the missing ChatGPT execution surface; a structured single-call adapter
cannot replace it. Standalone historical probes are developer experiments,
not application entry points.

## Execution contract and ownership

`ai_contracts.execution.StructuredExecutionProvider` describes the existing
`request`/`request_visual` interface, capability checks and static status.
`ChatGPTPlanProvider` implements it in place, preserving its import identity,
`provider_name`, prompts, schemas and lecture call signatures.
It supports structured text and visual reasoning; audio transcription remains
unsupported. A separate `agent_model(model)` execution surface supplies an Agents
model for Plan. This keeps the small lecture contract free of agent SDK types.

All ChatGPT credentials and requests stay local. The provider imports no backend
client, sends only to the existing OpenAI resource, and never forwards tokens to
University Copilot. Backend device credentials and university credentials remain
separate, in their existing stores. No backend/ledger/payment code changed.
Creating a provider or inspecting status creates no HTTP/auth client, refreshes
no token, and makes no request. Clients initialize lazily on execution.

## Lecture adapters

The existing provider is now the execution adapter; no second lecture transport
was introduced. Alignment, note extraction, evidence repair and visual fallback
retain their strict response model identities and exact prompt constants.
Text still serializes payloads with `json.dumps(..., ensure_ascii=False)`.
Visual still serializes the same text followed by a PNG data URL. Model resolution,
image selection/rendering, schema names, caching, resume, fallback conditions and
stage outputs are unchanged. Usage adds metadata fields without changing outputs.

## Plan adapter and deliberate activation boundary

`ChatGPTAgentModel` retains the pinned Agents SDK's request/tool conversion while
replacing its transport with the local ChatGPT SSE client. It returns typed SDK
output items, including function calls and reasoning items. Stateless requests
ask for encrypted reasoning content and replay full history/tool results with
matching `call_id`, without server-side conversation storage. The SDK Runner
still dispatches tools, applies the 20-turn limit and maintains conversation state.
No API-key client is created in this path. SDK model-data logging and tracing
are disabled; raw tokens/prompts/responses are not logged by the adapter.

Plan's instructions, six tools, deterministic service checks, confirmed context,
history update, result formatting and controller handoff remain intact. Tools
cannot approve, save, register or write. Existing UI approval, Save and Register
executor boundaries remain authoritative. Cancellation discards pending model
results and prevents further tool turns. A blocking local read may finish in its
daemon request thread until the socket timeout (45 seconds for the Plan factory);
it cannot resume a cancelled conversation or execute a consequential action.

Phase 6 does **not** silently change existing Plan users to a different provider.
The new Plan path is explicit local configuration or an injected execution
provider, without a new UI decision:

```powershell
$env:UNIVERSITY_COPILOT_PLAN_PROVIDER = 'chatgpt_plan'
```

It reuses the existing Research Assistant `settings.yaml` model without reading
or requiring its API key. The model must be available to the connected ChatGPT
account; an unavailable model fails explicitly. No alternate model is selected.
Missing/expired-invalid credentials fail the noninteractive preflight rather
than opening an unexpected OAuth browser. Connect through the existing Materials
ChatGPT action or `python -m lecture_note_pipeline authenticate`.

The default selection name remains `legacy_api` to avoid silently changing
providers. That legacy path now requires both development mode and explicit
compatibility authorization, as required by the brief:

```powershell
$env:UNIVERSITY_COPILOT_BUILD_MODE = 'development'
$env:UNIVERSITY_COPILOT_ALLOW_DIRECT_REASONING = '1'
$env:UNIVERSITY_COPILOT_PLAN_PROVIDER = 'legacy_api'
```

This is an intentional configuration restriction, not complete configuration
equivalence: a previously unflagged direct-API Plan invocation now fails closed.
The production/pilot legacy path is prohibited even with the opt-in flag.
Lecture direct API reasoning and its explicit compatibility fallback retain the
same development-only guard. No automatic fallback was added. Remove these
desktop reasoning compatibility paths when Phase 7's authoritative routing and
backend Plan tool execution are ready; backend structured reasoning alone does
not yet supply Plan's agent session. Transcription selection is unchanged.

## Status, failures and usage

Static status distinguishes disconnected, connected, expired-refreshable and
reauthentication-required credentials, checking the existing required scope.
Capability support reports transcription as unsupported. Runtime failures record
authentication, ineligibility, usage exhaustion/rate limit, unsupported execution,
temporary unavailability, timeout, malformed output or unknown failure. These
are safe categories, not raw provider error strings. Temporary and malformed
failures are cleared by a subsequent successful execution. A refreshable status
is optimistic; refresh can still fail at execution time.

`FailureKind.routing_failure` maps these categories into the unchanged Phase 2
runtime failure vocabulary. Timeout, malformed and unknown failures become
temporary-unavailable for routing, while retaining their detailed execution
category. No mapping triggers fallback or retries outside the existing bounded
transport policy. HTTP 401/403/429 and SSE quota/auth errors receive distinct
categories; response bodies are never surfaced. Unrecognized SSE codes remain
unknown. A 429 does not prove permanent allowance depletion: the shared category
represents an observed limit and makes no claim about remaining plan allowance.

Usage includes model, opaque request ID where available, input/cached-input/
output/reasoning/total tokens, multimodal flag, latency and provider/billing domain
`chatgpt_plan` (`CHATGPT_PLAN` enum value). SDK agent usage remains available in
Runner results, with normalized metadata on the provider/model's `last_usage`. A response
ID is retained only as an opaque fallback when the server omits its request ID.
Absent counts retain existing zero defaults; they are not a plan balance. No
Copilot Credits, price, settlement or exact ChatGPT allowance is invented.

## Registry and availability

ProviderRegistry now holds explicit execution instances separately from immutable
descriptors via `executor(provider_id)`. Desktop construction registers the lazy
ChatGPT execution provider. Descriptors identify `structured_reasoning` and
`agent_session` surfaces for ChatGPT; Copilot describes structured reasoning and
audio, without claiming an API Plan agent session. Backend adapters remain
explicitly constructed using their own backend device token, not ChatGPT auth.

Availability uses local expiry/scope-aware ChatGPT status and restricts direct API
reasoning observations to the development compatibility flag. Cached backend
capability observation remains opt-in and performs no render-time HTTP. Composite
lecture gating still handles cached transcripts and optional visual reasoning.
Phase 2's Plan route describes capability readiness; it does not select the
current runtime adapter or validate Research Assistant model settings. The
explicit Plan selection above remains necessary until Phase 7. Tests exercise
ChatGPT-first policy and require authorization after every runtime failure;
registry lookup never automatically invokes either provider.

## Verification and live smoke

Default tests use fake local auth, fake SSE/HTTP, synthetic university fixtures
and temporary databases. The Phase 6 test fixture blocks external HTTP through
requests/httpx transports. Coverage includes all four lecture schema paths,
text/visual construction and usage, expiry states, unsupported audio, HTTP/auth/
timeout/schema failures, actual Agents tool dispatch, tool-result replay,
conversation continuation, no backend instantiation, no token/prompt logging,
cancellation and development restrictions. Existing auth tests exercise refresh,
PKCE/callback validation and identity checks; pipeline tests cover cache/resume.
Existing Plan/Register checks cover human approval and handoff security.

```powershell
.\.venv\Scripts\python.exe -B chatgpt_provider_phase6_check.py
.\.venv\Scripts\python.exe -B -m pytest -q tests lecture_note_pipeline/tests
.\.venv\Scripts\python.exe -B planning_check.py
```

Optional live tests are **not run by default**. Authenticate locally first, then
use the same account-accessible model already configured for your test:

```powershell
$env:UNIVERSITY_COPILOT_RUN_LIVE_CHATGPT = '1'
.\.venv\Scripts\python.exe -B chatgpt_provider_phase6_live_smoke.py text --model '<existing-model>'
.\.venv\Scripts\python.exe -B chatgpt_provider_phase6_live_smoke.py visual --model '<existing-model>' --image 'C:\path\disposable.png'
.\.venv\Scripts\python.exe -B chatgpt_provider_phase6_live_smoke.py plan --model '<existing-model>'
Remove-Item Env:UNIVERSITY_COPILOT_RUN_LIVE_CHATGPT
```

The Plan live smoke uses a synthetic read-only tool and no university connection;
the offline suite exercises the full application Plan wrapper. Live smokes may
consume the user's ChatGPT allowance. They print no response or credential data.
No live service execution was performed during implementation.

No new dependency is needed: the adapter uses the existing pinned
`openai-agents==0.19.1`, `openai==2.50.0`, Pydantic and requests. It uses SDK request
conversion/usage helpers; upgrading those pins requires running the real Runner
offline test. The compatibility normalizer handles an omitted newer SDK
cache-write counter without changing recorded plan usage.

## Deferred work

Phase 7: authoritative ChatGPT-first routing, API-only mode, explicit paid fallback
preferences and authorization, runtime failover, unified setup, and credit UX.
Phase 8: hosting/PostgreSQL/Alembic, packaging, clean-machine and updater work.
Phase 9: automated payments/invoicing. None is activated by this integration.

Responses tool replay follows the official [function calling guide](https://developers.openai.com/api/docs/guides/function-calling).

## Phase 6 file manifest

- `ai_contracts/execution.py`: minimal execution/status/failure contracts.
- `lecture_note_pipeline/providers.py`: shared local ChatGPT execution implementation.
- `lecture_note_pipeline/chatgpt_agent.py`: Agents model/transport adapter.
- `planner/runtime.py`: explicit provider seam and legacy development guard.
- `planner/controller.py`: safe classified ChatGPT failure messages.
- `companion/ai/providers.py`: execution surfaces and explicit registry lookup.
- `companion/ai/availability.py`: local credential readiness and compatibility gating.
- `tests/conftest.py`: external-HTTP guard extended to Phase 6.
- `tests/test_chatgpt_provider_phase6.py`: offline execution and security coverage.
- `planning_check.py`: existing API regression fixtures explicitly opt into compatibility.
- `chatgpt_provider_phase6_check.py`: offline checkpoint.
- `chatgpt_provider_phase6_live_smoke.py`: opt-in text/visual/read-only-tool smokes.
- This document, the architecture audit index and root `README.md`: runbooks.

Existing unrelated worktree modifications were retained. No dependency pin,
OAuth implementation, backend financial code or user credential was changed.

## Recorded validation

- Combined `tests` and lecture suite: **239 passed, 14 subtests passed**.
- Phase 6 execution/security suite: **20 passed**.
- Plan's existing standalone suite: **37 passed**.
- Phase 1/2, backend Phase 3/3 UI/4/5A/5B standalone checks passed.
- Register, Academic (57 tests), UI smoke/redesign, startup authentication,
  synced login, login integration and all three TOTP checks passed.
- Materials discovery/disambiguation, download and lecture-note checks passed.
- `pip check` passed. Plan instruction literal matches Git HEAD exactly;
  `chatgpt_auth.py` has no diff.
- Two existing upstream Starlette/httpx/anyio deprecation warnings remain.
- Optional live smokes were not run; real account/model eligibility is not
  established by offline tests.

## Live smoke follow-up: sparse terminal output

User-run text and visual smokes passed after fixing the smoke schema to forbid
additional properties. Plan diagnostics then showed a function call in
`response.output_item.done` but zero items in `response.completed.output`.
The parser had discarded the finalized streamed item, so Runner never received
the function call. This was an adapter defect, not evidence that the account
could not call tools.

The SSE parser now retains finalized output items by output index and uses them
when the terminal envelope has empty/missing output. Populated terminal output
remains authoritative. Added/partial items are never replayed, a successful
completion event is still required, and reasoning/function IDs, encrypted
reasoning and complete arguments remain intact. Tests cover the exact sparse
terminal shape through the real Runner and read-only smoke, including the final
assistant message, ordering, duplicate events and terminal authority. Safe
failure diagnostics contain fixed counters only; no response or argument data.
The smoke explicitly requires its first tool call and checks actual execution;
production Plan retains its original tool-choice behavior.
