# 04 — ChatGPT plan-backed integration

## Authentication

**CODEBASE FACT.** `lecture_note_pipeline/chatgpt_auth.py:ChatGPTPlanAuth` implements a loopback OAuth authorization-code flow with PKCE, random state and nonce. It uses:

- authorize: `https://auth.openai.com/api/accounts/authorize`;
- token: `https://auth.openai.com/api/accounts/oauth/token`;
- OIDC discovery/JWKS for ID-token validation;
- resource `https://api.openai.com/v1`;
- scopes `openid profile email offline_access resource.invoke chatgpt.tokens.use.direct`.

`validate_id_token` verifies signature and issuer/audience/time/nonce claims. `validate_callback` checks state and issued client identity. Dynamic registration metadata stores only host/public client identifiers under `~/.university_copilot/lecture_note_pipeline`; tokens are not written there.

## Token storage and refresh

**CODEBASE FACT.** `WindowsCredentialStore` writes access, refresh, ID token, client ID, subject, scopes and expiry to Windows Credential Manager target `UniversityCopilot/LectureNotePipeline/ChatGPTPlan`, split into fragments because of generic-credential size limits. `ChatGPTPlanAuth.access_token` returns an unexpired token, refreshes when within 60 seconds of expiry, or starts interactive authorization. Refresh validates the new ID token and stable subject before replacing credentials.

**CODEBASE FACT.** Materials exposes connection through `LectureNoteController.connect_chatgpt`, which runs `authenticate()` in `_LectureNoteWorker`. A normal pipeline run performs `access_token(interactive=False)` preflight; missing/invalid authorization becomes `auth_required` and reveals the Connect ChatGPT button.

## Inference transport

**CODEBASE FACT.** `ChatGPTPlanProvider`:

- obtains an account model catalog from `/v1/models` and requires the configured model to be present;
- defaults to `gpt-5.6-sol` through `ReasoningConfig`;
- posts to `/v1/responses` with bearer token, `reasoning.effort`, strict JSON Schema, `store:false`, and `stream:true`;
- parses SSE deltas and requires `response.completed`;
- supports text and base64 PNG input;
- retries only 408/429/5xx and connection/timeout failures, bounded by `max_retries` (default 2);
- records input/output/reasoning/total tokens, latency, model, provider, and multimodal flag.

There is no general streaming UI; streaming is consumed internally and only the completed structured object reaches pipeline stages.

## Fallback and availability

`ExplicitFallbackProvider` uses API reasoning only after plan provider or plan rate-limit failure and only when `allow_api_fallback` is explicitly true. It annotates usage with `fallback_used`. No fallback exists for transcription because ChatGPT plan is not used for that endpoint.

**CODEBASE FACT.** ChatGPT connection state is feature-specific to lecture notes; there is no application-wide AI connection registry. Plan does not use this working integration and instead calls the API directly.

## Reusable and fragile parts

**RECOMMENDATION — reuse:** `ChatGPTPlanAuth`, `WindowsCredentialStore`, ID-token validation, `ChatGPTPlanProvider`, SSE parser, structured-output validation, usage normalization, and explicit fallback wrapper.

**RECOMMENDATION — wrap:** expose the provider through a common availability/capability interface. Move its state out of `LectureNoteController` so Plan can consume the same connection without importing lecture pipeline orchestration.

**RECOMMENDATION — keep feature-specific:** alignment/notes schemas, prompts, evidence validation, caching and reconciliation.

**INFERENCE — fragile assumptions:** the direct plan-use scope and account model catalog are product-specific/possibly evolving; default model availability is validated only at request time; credential storage is named under `LectureNotePipeline`; HTTP/SSE handling is custom; and the locally stored dynamic registration shape assumes current OpenAI authorization behavior. Preserve with characterization tests rather than copying it into another implementation.

Relevant tests: `lecture_note_pipeline/tests/test_plan_reasoning.py` covers ID-token/callback validation, secure store behavior, SSE parsing, provider fingerprints, retry/fallback and model resolution. `materials_lecture_notes_check.py` covers off-thread connection and auth-required UI behavior.
