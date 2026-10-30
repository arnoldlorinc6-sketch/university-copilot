# 13 - Phase 1 optional AI implementation

## Scope

**CODEBASE FACT.** Phase 1 adds `companion.ai_availability.AIAvailability`, a temporary two-flag state for the existing Plan and lecture-note paths. It performs local configuration and secure-store checks only. It does not initialize an OpenAI client, refresh a token, authenticate, or make a network request.

This is intentionally smaller than the provider/capability design proposed for Phase 2. `AIAvailability.fixed` provides deterministic test injection; `detect` represents current production configuration; `refresh` lets the existing user-triggered ChatGPT connection update lecture-note availability.

## Gating boundaries

- **CODEBASE FACT.** `planner.controller.PlanningController.request` rejects only `chat` when Plan AI is unavailable, before creating `PlanningSession` or `PlanningWorker`. `companion.plan_view.PlanView` displays a native setup card and hides the AI planning content. The current worker, agent/tool loop and Plan-to-Register handoff are unchanged.
- **CODEBASE FACT.** `materials.lecture_notes.LectureNoteController.start` rejects unavailable AI before input validation, worker creation, auth preflight or pipeline construction. `companion.materials_view.MaterialsView` disables only lecture-note execution and displays a setup card. Subject/week/lecture selection, Moodle search, retrieval, local files, input selection/reset and opening existing annotated PDFs remain independent.
- **CODEBASE FACT.** The Materials setup action invokes the existing user-triggered ChatGPT connection flow. It does not run automatically. Plan uses a neutral placeholder because the current Research Assistant/API-key configuration is not an appropriate distributed setup screen.

## Files changed

- `companion/ai_availability.py`
- `companion/plan_view.py`
- `planner/controller.py`
- `companion/materials_view.py`
- `materials/lecture_notes.py`
- `materials/service.py`
- `companion/window.py`
- `ai_optional_phase1_check.py`
- this implementation note

## Test strategy

**CODEBASE FACT.** `ai_optional_phase1_check.py` is fully offline. It covers absent configuration, injectable fixed state, three browser/workspace surfaces, all five Copilot tabs, no eager OpenAI client construction, Plan UI/controller gating, preservation of the Plan worker boundary, Materials non-AI controls, controller-side lecture-note gating and preservation of the existing injected pipeline boundary.

Existing startup, UI, Plan, Materials, authentication, TOTP, Register and Academic checks remain the regression suite. No paid/live inference is required.

## Known limitations and deferred work

**RECOMMENDATION.** Replace the two flags in Phase 2 with the audited atomic capabilities, normalized provider status/result types and routing policy. Phase 1 deliberately does not distinguish partial lecture stages, estimate usage, manage credits, connect a backend, route providers or expose final unified AI settings.

**IMPLEMENTATION UPDATE.** Phase 2 replaced these stored flags with `companion.ai` provider descriptors and derived feature routes. `companion.ai_availability` remains only as a backwards-compatible import path.

The current lecture-note path still requires both its existing local API transcription configuration and stored ChatGPT-plan authorization. A successful ChatGPT connection refreshes the temporary state, but missing API configuration remains a neutral incomplete-setup state; the application does not solicit a user API key.
