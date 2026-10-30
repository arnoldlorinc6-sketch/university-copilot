# University Copilot AI architecture audit

Phase 0 audit, 2026-10-27. This report is audit-only: no production source, configuration, credentials, tests, or persistent application state were changed.

## Executive summary

**CODEBASE FACT.** The desktop currently has five production AI stages: Plan conversation/tool orchestration, lecture transcription, text alignment, selective visual alignment, and note extraction. They use two largely separate stacks. Plan directly constructs an API-key-backed `AsyncOpenAI`/Agents runner in `planner.runtime.run_chat`. Lecture notes use a small reasoning-provider boundary (`lecture_note_pipeline.providers.ReasoningProvider`) for alignment, visual fallback, and notes, while transcription remains a direct API-key-backed `OpenAITranscriber`. Three standalone probe scripts contain additional direct ChatGPT-plan Responses calls.

**CODEBASE FACT.** Keepalive, Register, Academic, Materials discovery/download, Neptun/Moodle authentication, TOTP, and local artifact handling have no model call. Their normal startup paths do not require an AI credential. Plan configuration is loaded only inside `run_chat`; lecture clients are created only after the user starts lecture-note processing. The main accidental coupling is product/UI semantics: Plan reports generic OpenAI configuration errors instead of an explicit unavailable capability, and Materials presents one `Transcribe` action for a composite pipeline requiring both paid API transcription and ChatGPT/API reasoning.

**RECOMMENDATION.** Introduce two small layers:

1. Provider capabilities: `reasoning.structured_text`, `reasoning.structured_visual`, and `transcription.audio`.
2. Feature capabilities derived from them: `plan_assistant` and `lecture_notes`.

Wrap the existing `ChatGPTPlanProvider`, `OpenAIAPIProvider`, `OpenAITranscriber`, and Plan runner rather than rewriting them. A router should prefer ChatGPT for eligible reasoning, require the University Copilot API for transcription, use API reasoning fallback only after explicit opt-in, and return a typed unavailable state when neither provider can satisfy a feature.

**RECOMMENDATION.** Move the OpenAI API key, API execution, user identity, authorization, credit balance, append-only ledger, rate limiting, and normalized usage/cost records to a University Copilot backend. Keep Neptun/Moodle credentials and sessions, TOTP, browser profiles, university automation, and downloaded files local. Use a separate product identity, preferably email magic-link enrollment followed by a securely stored device/session token for the closed pilot; never derive product identity from Neptun or Moodle credentials.

**RECOMMENDATION.** Phase order: (1) characterize and gate optional AI, (2) introduce shared capability/status contracts locally, (3) build backend identity/job skeleton, (4) add append-only credits and idempotent authorization, (5) move API transcription/reasoning execution behind the backend, (6) wrap ChatGPT plan access in the shared provider/router, (7) add explicit hybrid fallback controls and pilot admin top-ups, (8) packaging/clean-machine validation, then (9) hosted payments.

## Report index

- [01 — Current AI surface](01_current_ai_surface.md)
- [02 — Non-AI features](02_non_ai_features.md)
- [03 — Materials and Plan boundaries](03_materials_plan_boundaries.md)
- [04 — ChatGPT plan integration](04_chatgpt_integration.md)
- [05 — OpenAI API integration](05_openai_api_integration.md)
- [06 — Credentials and startup](06_credentials_startup.md)
- [07 — Capability and provider design](07_capability_provider_design.md)
- [08 — Hybrid routing](08_hybrid_routing.md)
- [09 — Backend boundary](09_backend_boundary.md)
- [10 — Credit metering and identity](10_credit_metering_identity.md)
- [11 — Risks and tests](11_risks_tests.md)
- [12 — Recommended phase plan](12_phase_plan.md)
- [13 — Phase 1 optional AI implementation](13_phase1_optional_ai.md)
- [14 — Phase 2 capability and provider contracts](14_phase2_capability_provider_contracts.md)
- [15 — Phase 3 backend identity, device pairing, and inert jobs](15_phase3_backend_identity_jobs.md)
- [16 — Phase 4 Copilot Credits ledger and reservations](16_phase4_credit_ledger.md)

- [17 — Phase 5A backend-owned lecture transcription](17_phase5a_backend_transcription.md)
- [18 — Phase 5B backend structured reasoning](18_phase5b_backend_reasoning.md)
- [19 — Phase 6 local ChatGPT execution integration](19_phase6_chatgpt_provider_integration.md)
- [20 — Phase 7 authoritative routing and pilot AI settings](20_phase7_authoritative_routing_pilot_ux.md)

## Inventory count

**CODEBASE FACT.** Five production AI feature stages were found. They reach models through five production invocation paths: Plan's Agents runner; API transcription; API structured text; API structured visual; and the ChatGPT-plan streaming Responses transport shared by text and visual reasoning. Three standalone feasibility scripts add three direct, non-production ChatGPT-plan Responses call sites: `chatgpt_chunk_alignment_probe.py`, `chatgpt_full_alignment_probe_fixed.py`, and `chatgpt_visual_fallback_probe.py`.
