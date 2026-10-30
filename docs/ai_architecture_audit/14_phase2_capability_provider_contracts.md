# 14 - Phase 2 capability and provider contracts

## Scope

**CODEBASE FACT.** Phase 2 replaces the temporary stored Plan/lecture-note booleans with provider descriptors, atomic capabilities, composite feature routes and deterministic routing decisions under `companion.ai`. The compatibility module `companion.ai_availability` only re-exports the new `AIAvailability`; it contains no parallel detection or state logic.

The contracts are descriptive. They make no authentication, allowance, model or network call and do not execute a provider.

## Provider and feature capabilities

**CODEBASE FACT.** `ProviderCapability` contains the three workloads present in the application:

- `STRUCTURED_TEXT_REASONING`
- `STRUCTURED_VISUAL_REASONING`
- `AUDIO_TRANSCRIPTION`

`FeatureCapability` contains `PLAN_ASSISTANT` and `LECTURE_NOTES`. `FeatureStage` preserves composition:

- Plan: structured text reasoning.
- Lecture transcription: audio transcription.
- Lecture alignment/note generation: structured text reasoning.
- Selective visual fallback: structured visual reasoning.

The Plan mapping describes the reasoning requirement. Its existing Agents tool-loop transport remains a separate current-execution constraint and is not generalized in this phase.

## Provider descriptors and billing domains

**CODEBASE FACT.** `ProviderDescriptor` records provider ID, static status, supported and locally available capabilities, reason and billing domain.

- `CHATGPT_PLAN` supports current plan-backed text and visual reasoning. It does not claim audio transcription. Its `CHATGPT_PLAN` billing domain includes the user's included allowance and any eligible ChatGPT purchased-credit continuation accepted by OpenAI. University Copilot does not distinguish those cases.
- `COPILOT_API` supports API text reasoning, visual reasoning and audio transcription. Its `COPILOT_API` billing domain represents University Copilot-owned API use and future Copilot Credits.

No prices, balances, ledger entries or payment concepts exist in these contracts.

## Routing decisions

**CODEBASE FACT.** `AIRouter` returns immutable `RouteDecision` and `FeatureRoute` objects. Decisions identify stage, capability, outcome, provider, billing domain, reason, API role, authorization requirement and optional runtime failure category.

The policy is:

1. Prefer available ChatGPT for every capability ChatGPT supports.
2. Use API directly when it is the only statically available provider.
3. Use API with role `REQUIRED` when ChatGPT does not support the capability, currently audio transcription. This is not fallback.
4. After a ChatGPT runtime failure, select API reasoning only when `api_fallback_allowed` is true. Otherwise return `AUTHORIZATION_REQUIRED` without a provider selection.
5. Keep usage exhaustion, ineligibility, unsupported execution, temporary unavailability and authentication-required failures distinct.

## Lecture-note mixed routing

**CODEBASE FACT.** A normal future lecture route may intentionally select API-required transcription and ChatGPT-preferred text/visual reasoning in one `FeatureRoute`. API-only jobs are representable. A valid cached transcript removes the transcription stage from route requirements; the existing pipeline remains responsible for validating its cache fingerprint. Visual reasoning can also be marked unnecessary for a job that cannot enter the visual fallback stage.

## Phase 1 gating migration

**CODEBASE FACT.** `PlanningController`, `PlanView`, `LectureNoteController` and `MaterialsView` now ask `AIAvailability.feature_available`. `AIAvailability` derives its answer from `ProviderRegistry` plus `AIRouter`. Local detection reads existing configuration/secure-store state without creating clients or refreshing tokens. Tests inject complete provider registries through `AIAvailability.for_testing` and never touch real credentials.

Lecture-note gating includes an existing `transcript.json` as a possible cached-transcript route. This is only an optimistic entry decision; the unchanged pipeline performs authoritative fingerprint validation and will request transcription through its current path if the cache is stale.

## Current execution versus future routing

### Current execution

- Plan still calls `planner.runtime.run_chat`, which constructs the existing API-backed Agents runner.
- Transcription still creates `OpenAITranscriber` inside `transcribe_audio` when its validated cache misses.
- Lecture text/visual reasoning still uses the existing provider construction and ChatGPT/API fallback implementation in `lecture_note_pipeline.providers`.
- OAuth, models, prompts, schemas, caching and Plan-to-Register handoff are unchanged.

### Future routing policy

The new router says ChatGPT is preferred for Plan reasoning when connected. **CODEBASE FACT.** Current Plan execution cannot yet consume `ChatGPTPlanProvider`; adapting its tool loop is intentionally deferred. Therefore a ChatGPT-only Plan route is architecturally available but is not yet an executable reroute. Phase 2 does not hide this discrepancy by silently selecting API.

The model also represents an API-only lecture job because the existing API implementations support all three atomic workloads. **CODEBASE FACT.** The current Materials controller still performs its existing ChatGPT preflight before constructing the pipeline, so API-only execution is not yet wired through this decision. This is a second representation/execution seam, not a provider change in Phase 2.

**RECOMMENDATION.** A later provider-integration phase must adapt the Plan tool-turn protocol before making route selection authoritative for execution. Backend/API execution migration must likewise occur before Copilot API credit authorization has operational meaning.

## Tests

`ai_capability_phase2_check.py` is offline and covers provider claims/status, all Plan availability combinations, mixed and API-only lecture routes, cached transcript behavior, ChatGPT-first preference, mandatory API use, authorized and unauthorized fallback, runtime failure categories, billing-domain separation, non-AI Materials controls and proof that routing constructs no model/auth client.

Phase 1 and existing Plan/Materials suites continue to prove that real execution reaches the same `run_chat` and lecture pipeline boundaries.

## Deferred work

- Provider execution adapters and authoritative execution routing.
- Plan ChatGPT tool-loop integration.
- University Copilot backend, user identity and device sessions.
- Credits, ledger, pricing and payments.
- Live allowance/eligibility polling.
- Persisted user fallback consent and final AI settings UX.
