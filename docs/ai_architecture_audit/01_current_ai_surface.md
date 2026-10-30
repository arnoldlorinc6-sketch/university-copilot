# 01 — Current AI surface

## Production inventory

| Feature/stage | Evidence and call boundary | Provider/model/authentication | Execution and data | Cache, retry, fallback, usage |
|---|---|---|---|---|
| Plan conversation and tool selection | `planner/controller.py:PlanningWorker.run` calls `planner.runtime.run_chat`; `planner/runtime.py:run_chat` constructs `Agent`, `OpenAIResponsesModel`, and `Runner.run` | OpenAI API; model comes from an external Research Assistant `settings.yaml`; key comes from `OPENAI_API_KEY` in process env or that external folder's `.env` | `PlanningWorker` QThread runs an asyncio loop. Input is conversation history, user message, confirmed context, and outputs from six constrained local tools. Output is assistant Markdown plus deterministic schedule state produced by tools. | SDK client uses `max_retries=0`; max 20 agent turns; UI cancellation cancels the task. No token/cost record or response cache. No provider fallback. AI is assumed when chat proceeds, but context parsing and deterministic evaluation can run without it. |
| Lecture transcription | `lecture_note_pipeline/transcription.py:transcribe_audio` calls `OpenAITranscriber.transcribe`; transport is `lecture_note_pipeline/api.py:OpenAITranscriber` | OpenAI API, default `gpt-transcribe`; OpenAI SDK default key discovery (`OPENAI_API_KEY`) | Materials starts `_LectureNoteWorker`; audio is deterministically split into 90-second windows with 2-second overlap and each temporary MP3 is uploaded to `audio.transcriptions.create`. Output is cleaned text segments with local/global time windows. | Fingerprint cache in `transcript.json`; `force_transcribe` bypasses it. SDK `max_retries=2`; rate limit is classified, other errors sanitized. No alternate provider. Usage collects request count/tokens when returned and total audio duration. |
| Text alignment | `lecture_note_pipeline/alignment.py:align` calls `adapter.request`; providers are in `lecture_note_pipeline/providers.py` and `api.py` | Default ChatGPT plan, `gpt-5.6-sol`; optional OpenAI API; optional explicit paid fallback | Bounded chunks contain normalized slide text and transcript segments. Strict Pydantic/JSON Schema output is reconciled deterministically. Runs in the same Materials worker thread. | Provider/model-aware stage and per-chunk caches. ChatGPT transport retries transient HTTP statuses up to configured 2 with bounded sleep; API SDK has 2 retries. `ExplicitFallbackProvider` acts only when configured. Full token, latency, provider, fallback, and request counts recorded. |
| Selective visual alignment | `lecture_note_pipeline/alignment.py:apply_visual_fallback` calls `adapter.request_visual` | Same reasoning provider/model as alignment; image-capable Responses input | Only suspicious sparse/gap/transition candidates are rendered to PNG and sent with bounded transcript/context. Strict decision schema; deterministic validation limits candidates and decisions. | Content-addressed per-decision cache; optional second bounded pass. Same provider retry/fallback. Records token usage, latency, rendered slide count, provider and fallback. |
| Note extraction | `lecture_note_pipeline/notes.py:extract_notes` calls `adapter.request` | Same reasoning provider, default `gpt-5.6-sol` | Batches of four slides receive normalized slide text plus only allowed aligned transcript evidence. Strict structured output is validated, evidence times are replaced by deterministic source times, and adjacent redundancy is removed locally. | Provider-aware per-batch cache plus reuse across compatible alignment changes; one bounded repair call exists for invalid evidence. Usage combines both calls. Explicit fallback follows provider policy. Rejected diagnostics are sanitized. |

## Provider and model mechanisms

**CODEBASE FACT.** `lecture_note_pipeline.providers.ReasoningProvider` already defines the narrow `request`/`request_visual` seam. `ChatGPTPlanProvider` streams `/v1/responses` with strict JSON Schema and `store:false`. `OpenAIAPIProvider` subclasses `OpenAIStructuredAdapter`. `ExplicitFallbackProvider` catches plan reasoning/rate-limit errors and invokes paid API only when `ReasoningConfig.allow_api_fallback` is true.

**CODEBASE FACT.** `PipelineConfig` defaults are `chatgpt_plan`, `gpt-5.6-sol` for reasoning, and `gpt-transcribe` for transcription (`lecture_note_pipeline/config.py`). Model and provider are included in reasoning cache fingerprints (`alignment_fingerprint`, `notes_fingerprint`).

## Standalone and development call sites

- `chatgpt_chunk_alignment_probe.py:run_alignment_probe`: one direct plan-backed text Responses request.
- `chatgpt_full_alignment_probe_fixed.py`: full alignment feasibility/usage probe using direct plan-backed Responses calls.
- `chatgpt_visual_fallback_probe.py:run_probe`: one direct plan-backed multimodal request.
- `lecture_note_pipeline/regression.py`: exercises the production `ChatGPTPlanProvider`; it is a harness rather than a new transport.

**RECOMMENDATION.** Keep probes out of distributed runtime/entry points. Do not use their duplicated OAuth/transport code as the basis for the common provider layer.

## Current optionality and local secrets

**CODEBASE FACT.** Plan and lecture-note stages currently fail only when invoked, so non-AI startup is possible. The Plan key is local and the desktop directly calls OpenAI. API transcription and optional API reasoning also call OpenAI from the desktop. ChatGPT plan access/refresh tokens are local in Windows Credential Manager. No production AI workload currently charges a Copilot credit balance.
