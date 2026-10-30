# 05 — OpenAI API integration

## API key locations

**CODEBASE FACT.** The desktop currently reads/uses the OpenAI API key locally in two ways:

1. Plan: `planner.runtime.configuration` loads a `planner_settings.json` research-directory pointer, reads its `settings.yaml` model, and obtains `OPENAI_API_KEY` from the process environment or that external directory's `.env` via `dotenv_values`.
2. Lecture pipeline: `lecture_note_pipeline.cli` calls `load_dotenv`; `OpenAITranscriber` and `OpenAIStructuredAdapter` construct `OpenAI()` without an explicit key, so the SDK reads `OPENAI_API_KEY` from local environment configuration. Materials uses these defaults when the worker creates `LectureNotePipeline`.

The key is not in Windows Credential Manager and the desktop makes OpenAI calls directly.

## Workloads

### Plan reasoning

- Boundary: `planner.runtime.run_chat`.
- SDK: `openai.AsyncOpenAI` plus `openai-agents` `Agent`/`Runner`/`OpenAIResponsesModel`.
- Endpoint semantics: Responses model with tools, `store:false`, tracing disabled, sensitive trace data disabled.
- Model: external Research Assistant `settings.yaml`, not a University Copilot setting.
- Concurrency: one `PlanningWorker` QThread; async agent loop inside it; parallel tool calls disabled.
- Retry: client `max_retries=0`; no app fallback/backoff.
- Usage: no token/request/cost capture.
- Cache: conversation history only, no response cache.

### Audio transcription

- Boundary: `OpenAITranscriber.transcribe`.
- Endpoint: `client.audio.transcriptions.create`, JSON response.
- Model: `gpt-transcribe` by default.
- Inputs: temporary bounded audio chunk, Hungarian language, deterministic glossary prompt.
- Retry: OpenAI SDK `max_retries=2`; rate limits classified.
- Usage/cache: request/token aggregation if returned, audio duration, and fingerprinted transcript cache.

### API reasoning and vision

- Boundaries: `OpenAIStructuredAdapter.request` and `request_visual`.
- Endpoint: `client.responses.create`, strict JSON Schema, `store:false`.
- Models: default `gpt-5.6-sol` for alignment/visual/notes.
- Retry: SDK `max_retries=2`; rate limits classified.
- Usage/cache: normalized token/latency/provider metadata; feature stages add provider-aware caches.
- Activation: explicit `reasoning.provider='openai_api'` or explicitly allowed plan fallback.

## Backend migration boundary

**RECOMMENDATION.** Move all three API-key-backed execution paths behind the University Copilot backend:

- Plan agent/model execution while retaining local tool authorization and deterministic schedule evaluation;
- transcription file jobs;
- structured text/visual reasoning used by lecture notes.

The backend should never receive Neptun passwords, TOTP, browser cookies, or durable Moodle/Neptun sessions. For Plan, a careful protocol is required: the backend may orchestrate reasoning, but the desktop must remain the authority that executes bounded read-only university tools and deterministic evaluation. Tool requests/results should be typed, scoped, size-limited and correlated to a job; no backend-issued instruction may bypass local validation.

**RECOMMENDATION.** Remove desktop `OPENAI_API_KEY` support only after backend parity and migration tests exist. During transition, label direct API mode developer-only; never silently choose it for distributed clients.
