# 09 — Backend boundary

## Server-owned responsibilities

- University Copilot user identity and authenticated device/session records.
- OpenAI API key and all API-key-backed request execution.
- Copilot credit balance projection and append-only ledger.
- Idempotent job authorization/reservation, settlement and release.
- Per-user/device rate limits, abuse controls and job concurrency.
- Model allowlist and server-side routing for API jobs.
- Normalized usage and provider cost records, correlated request/job IDs, status and result metadata.
- Admin/manual credit top-up with immutable actor/reason/audit data.
- Later payment-provider event processing, isolated from AI execution.

## Local-only responsibilities

- Neptun username/password and TOTP seed.
- Neptun and Moodle Requests sessions, bearer tokens, cookies and browser profiles.
- Browser automation and university API calls.
- Registration authorization/execution and keepalive.
- Downloaded slides/audio, lecture artifacts and local file opening.
- Local schedule rules, approval state and Register queue.
- ChatGPT plan OAuth tokens, because they represent the user's own optional account connection.

## Data crossing the boundary

**RECOMMENDATION.** Send only feature job inputs needed for the selected AI operation. For lecture jobs this may include bounded audio chunks, slide/transcript text, or rendered candidate images. For Plan, send conversation/model messages and bounded tool results; never send university login credentials/session material. Apply explicit size, retention and deletion policies because course materials and transcripts may contain personal or copyrighted data.

Return typed results and normalized usage/job metadata. The desktop should validate structured results using current Pydantic/domain checks before saving them locally.

## Current conflicts

- `planner.runtime` and `lecture_note_pipeline.api` execute OpenAI API calls on the desktop with a local owner key.
- Plan configuration depends on an external Research Assistant folder.
- No product identity, backend session, credits or job authorization exists.
- Usage is stored only locally and is not authoritative for charging.

The university-session architecture does not otherwise conflict with the proposed boundary. Its strong separation is beneficial and must be preserved.

## Suggested backend contracts

- `POST /v1/jobs` with idempotency key, capability, input manifest, routing consent and client version.
- bounded upload mechanism for large audio/images;
- `GET /v1/jobs/{id}` for status/result metadata;
- `POST /v1/jobs/{id}/cancel` as best-effort cancellation;
- `GET /v1/credits` for balance and recent ledger projection;
- pilot-only admin top-up endpoint protected by separate admin authorization.

Do not expose raw provider errors or provider credentials. Credit settlement must be transactional with the provider usage record and idempotent job state.
