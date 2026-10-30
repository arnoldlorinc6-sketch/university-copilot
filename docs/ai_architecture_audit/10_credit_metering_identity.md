# 10 — Credit metering and identity

## Existing usage evidence

`lecture_note_pipeline.models.StageUsage` and `UsageDocument` already record:

- request count;
- provider/model and providers used;
- fallback flag;
- input, output, reasoning and total tokens;
- total and per-request latency;
- multimodal flag;
- transcription audio duration;
- cache hit;
- rendered slides inspected.

`LectureNotePipeline.run` updates `usage.json` after each stage, preserving partial progress. Alignment/notes per-chunk caches also retain usage. Tests assert request counts, tokens and cache behavior (`test_pipeline.py`, `test_plan_reasoning.py`, `test_visual_alignment.py`).

## Gaps for charging

- Plan records no usage at all.
- Transcription usage may omit tokens; audio duration is the reliable workload metric.
- No provider request ID, backend job ID, user/device identity, timestamps, model revision, price/cost snapshot, currency, ledger entry, reservation or idempotency key exists.
- Local usage files are user-controlled and cannot be authoritative for server credits.
- Cache-hit semantics are stage-local and need normalization; a cached job should not create a new provider charge.
- Fallback can involve multiple providers/calls but is summarized rather than represented as chargeable line items.

**RECOMMENDATION.** Normalize server-side usage as immutable per-provider-call events and derive job totals. Retain current local `UsageDocument` as diagnostic/provenance data, not billing authority. Do not invent pricing until observed provider billing units and pilot policy are fixed.

## Minimum pilot identity

### Codebase facts

No University Copilot product account exists. Current identities are unrelated: local Neptun/Moodle credentials and the ChatGPT OAuth `subject`. Neither is suitable as the product account key.

### Recommendation

Use a small independent identity model:

- `user_id` opaque UUID;
- verified email address;
- `device_id` plus revocable device/session credential;
- roles (`user`, `admin`) for manual top-ups;
- timestamps/status and terms/privacy version as required;
- credit ledger and jobs reference `user_id`, never Neptun ID.

For a closed Windows-desktop pilot, email magic-link enrollment followed by a long-lived rotating device refresh token in Windows Credential Manager is the smallest usable option. It avoids another password database and supports admin-selected pilot users. A short-lived access token authenticates backend calls. Device pairing is a reasonable later addition if distributing magic links across devices becomes awkward.

**RECOMMENDATION.** Keep ChatGPT connection identity feature/provider-specific. Do not use its `subject` as the Copilot user ID. Never upload or compare Neptun username/password/TOTP to establish product identity.
