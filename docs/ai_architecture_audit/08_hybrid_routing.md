# 08 — Hybrid routing

## Routing policy

1. Resolve a feature to atomic capabilities.
2. Prefer a connected ChatGPT plan provider for eligible structured reasoning.
3. Route transcription to the University Copilot API because ChatGPT plan does not currently provide that path.
4. Route reasoning to the Copilot API when ChatGPT is absent or unsupported and API use is enabled.
5. Fall back from ChatGPT to paid API only when the user has explicitly enabled paid fallback and the backend authorizes sufficient credits.
6. Cache hits bypass provider routing/charging but must still be validated against the stage fingerprint.
7. No provider returns a typed unavailable/setup state; it never silently attempts a paid call.

## Availability matrix

| Configuration | Plan | Transcription | Alignment/notes | Visual fallback | UX |
|---|---|---|---|---|---|
| No AI | Unavailable; deterministic existing plans/context may render | Unavailable | Unavailable except cached artifacts | Skip/unavailable | Show AI setup state only in Plan and lecture-note card. Non-AI features remain enabled. |
| ChatGPT only | Eligible after Plan is adapted to the shared ChatGPT tool protocol; currently not supported by Plan code | Unavailable | ChatGPT preferred | ChatGPT preferred | Lecture-notes composite remains blocked unless transcript is already valid/cached; explain missing transcription. |
| Copilot API only | API reasoning | API transcription | API reasoning | API visual reasoning if backend supports it | Check backend session and credit authorization before starting paid work. |
| ChatGPT + Copilot API | ChatGPT reasoning preferred; API fallback only if enabled | API transcription | ChatGPT preferred; API fallback only if enabled | ChatGPT preferred; API fallback only if enabled | Show route and whether fallback may consume credits before execution. |

## Actual workload mapping

- Plan: ChatGPT should eventually be preferred, but current Plan uses `openai-agents` with API key. A compatibility phase is required before claiming ChatGPT support.
- Transcription: always Copilot API unless a future supported local/plan transcription provider is deliberately added.
- Text alignment and notes: current `ExplicitFallbackProvider` already demonstrates the desired opt-in fallback policy.
- Visual fallback: use the same explicit policy; if unavailable, retain text-first ambiguous results rather than failing non-AI Materials acquisition.

**RECOMMENDATION.** Persist routing consent as policy, not as provider availability. “Copilot API connected” must not itself authorize paid fallback. Each job should record the selected route and credit estimate/authorization outcome.
