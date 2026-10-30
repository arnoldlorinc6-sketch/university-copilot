# 12 - Recommended implementation phases

The expected sequence is sound, with one added local-contract phase before backend work. This reduces the chance that server migration changes domain behavior at the same time as transport behavior.

## Phase 1 - Characterize and gate optional AI

- **Scope:** add missing characterization tests; expose typed feature availability for Plan and lecture notes; keep every non-AI path active.
- **Likely modules:** `planner/controller.py`, `companion/plan_view.py`, `materials/lecture_notes.py`, `companion/materials_view.py`, startup/UI checks.
- **Preserve:** lazy startup, UI-thread isolation, Plan approval, Materials acquisition.
- **Tests:** clean startup without AI; feature-local unavailable states; current fixture suites.
- **Dependencies:** none.
- **Paid/live calls:** no.

## Phase 2 - Introduce local capability and provider contracts

- **Scope:** add atomic/feature capability types, normalized status/result/usage/errors, provider adapters and a local policy router. Initially wrap existing implementations without changing routes.
- **Likely modules:** new `ai/` or `copilot_ai/` package; adapters around `lecture_note_pipeline.providers`, `lecture_note_pipeline.api`, and `planner.runtime`.
- **Preserve:** current ChatGPT auth manager, pipeline fingerprints/caches, Plan tool loop and domain schemas.
- **Tests:** provider contract suite; routing matrix with fake providers; cache/fallback regression.
- **Dependencies:** Phase 1 characterization.
- **Paid/live calls:** no.

## Phase 3 - Backend skeleton and independent product identity

- **Scope:** create authenticated backend service, user/device/session records, job state machine, idempotency, upload/result contracts and a desktop backend client. Use pilot magic-link enrollment and a secure device credential.
- **Likely modules:** new backend project/package, desktop backend client, dedicated Credential Manager adapter, capability-status integration.
- **Preserve:** all university and ChatGPT credentials/sessions remain local and independent; backend failures remain feature-local.
- **Tests:** API contract, auth/session revocation, idempotent job creation, authorization and clean-device enrollment.
- **Dependencies:** Phase 2 result/error contracts.
- **Paid/live calls:** no; provider execution can remain fake.

## Phase 4 - Credit ledger and pilot administration

- **Scope:** append-only ledger, balance projection, reservation/settlement/release transactions, admin manual top-up and immutable audit fields. No payment processor.
- **Likely modules:** backend identity/job database, ledger service, admin endpoint/tool, desktop balance status.
- **Preserve:** credits authorize only paid backend jobs; ChatGPT availability never spends credits implicitly.
- **Tests:** concurrency, insufficient balance, duplicate idempotency keys, cancellation/release, admin authorization and audit history.
- **Dependencies:** Phase 3 identity and jobs.
- **Paid/live calls:** no.

## Phase 5 - Move API-backed AI execution behind the backend

- **Scope:** move transcription first, then structured text/visual API reasoning. Keep the OpenAI key and allowlist server-side; add normalized provider-call usage and transactional settlement.
- **Likely modules:** backend workers/providers; desktop backend provider adapter; `lecture_note_pipeline/transcription.py`, provider construction and Plan API adapter.
- **Preserve:** local pipeline orchestration, validation, caches, partial resume, cancellation and artifact ownership. Never upload university auth material.
- **Tests:** fixture-backed backend execution, usage normalization, cache-hit/no-charge, transient/retry/cancel semantics and sanitized errors.
- **Dependencies:** Phases 2-4.
- **Paid/live calls:** not for the main suite; one bounded staging smoke per provider/model is justified after fixtures pass.

## Phase 6 - Integrate ChatGPT connection into the shared provider layer

- **Scope:** adapt `ChatGPTPlanProvider` to the common provider contract and adapt Plan only after its tool-turn requirements are characterized. Keep feature-specific connection controls/status.
- **Likely modules:** `lecture_note_pipeline/providers.py`, `chatgpt_auth.py`, shared router, `planner/runtime.py`, Plan/Materials views.
- **Preserve:** PKCE/OIDC/token storage and stable-subject validation; `store=false`; strict schemas; local Plan authority boundary.
- **Tests:** OAuth fakes, refresh/mismatch, provider contract, Plan tool loop and lecture cache compatibility.
- **Dependencies:** Phase 2 contracts; backend is useful but not required for ChatGPT-only reasoning tests.
- **Paid/live calls:** no routine paid API call; a user-authorized connected-account smoke may be run separately.

## Phase 7 - Hybrid routing and pilot UX

- **Scope:** activate the policy matrix, explicit API-fallback consent, preflight capability/credit display, route provenance and pilot manual top-up UX.
- **Likely modules:** router/policy, capability status UI, Plan and Materials action cards, backend credit client.
- **Preserve:** no silent paid fallback; cached work is preferred and not recharged; partial capabilities are explained locally.
- **Tests:** all four availability combinations, consent persistence/revocation, insufficient credits, route provenance and failure isolation.
- **Dependencies:** Phases 4-6.
- **Paid/live calls:** no for acceptance tests; bounded staging smoke only.

## Phase 8 - Packaging, security and clean-machine validation

- **Scope:** package only required desktop dependencies; remove the local OpenAI key path after migration; document data handling; validate upgrades, credential migration and clean Windows installation.
- **Likely modules:** requirements/build files, installer, startup diagnostics, configuration documentation.
- **Preserve:** existing user artifacts and credentials; no automatic logout or cache deletion during upgrade.
- **Tests:** clean VM install, offline startup, upgrade/rollback, secret scan, dependency/license scan and packaged UI smoke.
- **Dependencies:** stable Phase 7 behavior.
- **Paid/live calls:** no, apart from an explicit final staging end-to-end smoke.

## Phase 9 - Automated payments

- **Scope:** payment provider, verified webhooks, purchase ledger entries, refunds/chargebacks, receipts and operational reconciliation.
- **Likely modules:** isolated backend billing integration and account UI.
- **Preserve:** provider billing events never mutate balances directly without an idempotent ledger entry; AI execution remains independent of payment webhooks.
- **Tests:** signed webhook fixtures, replay/idempotency, refund/chargeback and reconciliation tests.
- **Dependencies:** a stable pilot ledger and measured real workloads from Phases 4-8.
- **Paid/live calls:** payment sandbox only until production launch.

**RECOMMENDATION.** Do not merge Phases 3-5 into one change. Identity/jobs, ledger correctness and provider execution have different failure modes and should each become reviewable behind offline tests before the next layer depends on them.
