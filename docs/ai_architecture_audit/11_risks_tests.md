# 11 - Migration risks and test coverage

## Preservation rules for high-risk areas

| Area | Evidence and risk | Preservation rule |
|---|---|---|
| ChatGPT plan-backed authentication | **CODEBASE FACT.** `lecture_note_pipeline.chatgpt_auth.ChatGPTPlanAuth` implements authorization-code OAuth with PKCE, state and nonce checks, OIDC/JWKS validation, refresh, stable-subject validation and fragmented Windows Credential Manager storage. `materials.lecture_notes.LectureNoteController` obtains an access token non-interactively before pipeline work. | **RECOMMENDATION.** Characterize the current flow before wrapping it. Preserve scopes, resource, token target, claim validation and stable-subject checks. A provider refactor must consume an access token through the existing auth object rather than copy or reinterpret stored token fragments. |
| Lecture pipeline caching and resume | **CODEBASE FACT.** `LectureNotePipeline.run` writes typed stage documents and `usage.json`; `transcription.py`, `alignment.py`, `visual_alignment.py` and `notes.py` use input/provider/model fingerprints and per-stage or per-chunk caches. Tests in `lecture_note_pipeline/tests/test_pipeline.py`, `test_plan_reasoning.py` and `test_visual_alignment.py` assert cache and usage behavior. | **RECOMMENDATION.** Keep artifact schemas, fingerprints and partial-resume semantics stable while wrapping providers. Add backend job identity as metadata rather than replacing local content fingerprints. A cache hit must not create a new provider call or credit charge. |
| Synchronized Neptun login | **CODEBASE FACT.** `companion.login.LoginOverlay`, `companion.controller.LoginCoordinator`, browser/API login checks, and the TOTP package coordinate two independent Neptun contexts. Moodle has its own controller/session/profile. Checks include `login_integration_check.py`, `synced_login_check.py`, `browser_login_check.py`, `moodle_auth_check.py` and `moodle_parallel_check.py`. | **RECOMMENDATION.** Do not import AI service startup into login coordination. Never send university credentials, TOTP, cookies or session tokens to the AI backend, and never make an AI-provider failure reset either university session. |
| Background workers and cancellation | **CODEBASE FACT.** Plan and Materials perform network/model work in worker objects on `QThread`; `PlanningController` and `LectureNoteController` own start, cancel, stale-result and cleanup behavior. | **RECOMMENDATION.** Keep all provider/backend I/O off the Qt UI thread. Preserve one active operation per controller, generation/stale-result guards, cooperative cancellation, worker drain on shutdown and sanitized signal payloads. |
| Materials state | **CODEBASE FACT.** `materials.service.MaterialsService` and `companion.materials_view.MaterialsView` support subject/date discovery, Moodle material lookup, download, local artifact reopen/replacement and lecture-note processing. Only `LectureNoteController.start` crosses into AI work. `materials_check.py`, `materials_disambiguation_check.py` and `materials_lecture_notes_check.py` cover these layers. | **RECOMMENDATION.** Gate only lecture-note creation. Keep discovery, download, existing-file display and opening available when no AI provider is configured. Do not make provider status part of Moodle/Neptun binding or acquisition state. |
| Plan to Register handoff | **CODEBASE FACT.** `planner.service.PlanningSession` owns context and approval state; model tools request local reads/evaluation; the UI calls `queue_payload`, and the host passes that payload to Register. The model does not execute registration. `planning_check.py`, `registration_check.py` and `preset_check.py` exercise the surrounding behavior. | **RECOMMENDATION.** Preserve local deterministic evaluation, explicit user approval and the typed queue handoff. A remote model/backend may propose a plan, but it must never arm or execute registration. |
| Secure storage | **CODEBASE FACT.** TOTP uses `totp.storage.WindowsTotpCredentialStore`; ChatGPT uses a separate target and fragmented credential records in `lecture_note_pipeline.chatgpt_auth`. Neptun credentials and the OpenAI key currently come from environment files. | **RECOMMENDATION.** Give the future Copilot device token its own typed, namespaced Credential Manager target and versioned schema. Add backward-compatible read/migration tests. Never reuse the TOTP or ChatGPT targets. |
| UI initialization | **CODEBASE FACT.** `neptun_app.main` creates the host without an AI client. Plan imports/constructs its API stack inside `planner.runtime.run_chat`; lecture providers are created only after `LectureNoteController` starts work. `startup_auth_check.py` and `ui_smoke_check.py` cover startup surfaces. | **RECOMMENDATION.** Capability checks must be lazy, bounded and side-effect free. Missing AI packages, credentials, network or backend must produce feature-local unavailable state and must not block the three-surface shell or non-AI tabs. |

## Existing test map

| Concern | Existing evidence |
|---|---|
| ChatGPT authentication/provider behavior | **CODEBASE FACT.** `lecture_note_pipeline/tests/test_plan_reasoning.py` covers plan-provider reasoning, fallback and cache behavior. `materials_lecture_notes_check.py` covers the Materials controller boundary. The OAuth implementation itself has no focused standalone test module. |
| OpenAI API | **CODEBASE FACT.** `lecture_note_pipeline/tests/test_pipeline.py` uses injected/fake transcribers and structured adapters; `test_executables.py` checks executable/config boundary behavior. There is no live paid call in the ordinary fixture suite and no shared API-provider contract suite. |
| Lecture pipeline | **CODEBASE FACT.** `test_pipeline.py`, `test_plan_reasoning.py`, `test_visual_alignment.py`, `test_annotation.py`, `test_boundary.py` and `test_executables.py` cover stage artifacts, validation, reconciliation, annotation, executable discovery, usage and caching. |
| Materials | **CODEBASE FACT.** `materials_check.py`, `materials_disambiguation_check.py`, `binding_matching_check.py` and `materials_lecture_notes_check.py` cover discovery/matching/controller integration with offline doubles. |
| Plan and Register | **CODEBASE FACT.** `planning_check.py`, `planner_rules_live_check.py`, `registration_check.py` and `preset_check.py` cover context/rules/queue and registration scheduling boundaries. |
| Startup and UI | **CODEBASE FACT.** `startup_auth_check.py`, `ui_smoke_check.py` and `ui_redesign_check.py` cover host construction and views. |
| Login/session isolation | **CODEBASE FACT.** `login_integration_check.py`, `synced_login_check.py`, `browser_login_check.py`, keepalive checks, and the Moodle shell/auth/parallel checks cover independent browser/backend contexts. |
| Secure storage and TOTP | **CODEBASE FACT.** `totp_import_check.py`, `totp_enrollment_check.py` and `totp_auto_login_check.py` cover import, enrollment and auto-login behavior. |

## Tests to add before refactoring

**RECOMMENDATION.** Add these as offline contract/characterization tests before moving calls:

1. Clean startup with AI SDKs, AI configuration, ChatGPT credentials and Copilot backend all absent, while every non-AI tab remains usable.
2. Feature-local gating: Plan unavailable without disabling Register; lecture notes unavailable without disabling Materials discovery/download/open.
3. A provider contract suite shared by ChatGPT-plan and backend fakes for typed text, visual, usage and error normalization.
4. The complete routing matrix, including explicit paid-fallback consent and a proof that provider availability alone never authorizes fallback.
5. Plan tool-protocol compatibility plus usage capture around every model turn.
6. ChatGPT OAuth refresh, malformed fragments, claim failure and stable-subject mismatch using local HTTP/credential fakes.
7. Backend idempotency, concurrent credit reservation, settlement/release and duplicate callback tests.
8. Cache-hit/no-charge, partial resume, provider/model fingerprint changes and multi-provider fallback line items.
9. Worker cancellation, stale completion, shutdown drain and reconnect/resume of a backend job.
10. Versioned device-credential storage and migration, with strict separation from TOTP and ChatGPT targets.

**INFERENCE.** The present suite provides a strong domain regression base, but provider/auth/backend contracts are the largest missing layer because the current product has no common router or University Copilot backend yet.
