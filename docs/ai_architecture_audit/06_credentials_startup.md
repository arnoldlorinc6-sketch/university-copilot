# 06 — Credentials and startup

## Credential map

| Credential/state | Current storage | Evidence | Future reuse assessment |
|---|---|---|---|
| Neptun username/password | Process environment/repository `.env`: `NEPTUN_USERNAME`, `NEPTUN_PASSWORD` | `neptun_session._load_credentials`; browser and Moodle credential workers reuse it | Keep local. Do not use as Copilot identity. Plain `.env` is a distribution risk independent of AI work. |
| Moodle username/password | Standalone package supports `MOODLE_*`, but host uses transient Neptun credentials | `moodle_acquisition.auth.load_credentials`; `companion.moodle_connect.configured_credentials` | Keep local/transient; no backend sharing. |
| Neptun TOTP seed | Windows Credential Manager target `UniversityCopilot/Neptun/TOTP` | `totp/storage.py` | Keep local. Adapter pattern is reusable, not the key/schema. |
| ChatGPT plan tokens | Windows Credential Manager target `UniversityCopilot/LectureNotePipeline/ChatGPTPlan`; public registration metadata under user home | `lecture_note_pipeline/chatgpt_auth.py` | Keep local. Rename/migrate target only with backwards-compatible tests. Could become app-global ChatGPT connection state. |
| OpenAI API key | Local environment or `.env`; Plan may read an external Research Assistant `.env` | `planner.runtime.configuration`; OpenAI SDK defaults | Must move to backend; do not migrate it to another desktop secure store for distribution. |
| Materials files/state | `%LOCALAPPDATA%/UniversityCopilot/Materials` | `materials.timeline.app_root`; `ArtifactStore` | Local-only. Contains downloaded university content and pipeline artifacts/usage. |
| Registration presets | Local application data and Windows task integration | `companion/registration_presets.py`; `windows_registration_task.py` | Local-only; unrelated to product identity. |

**RECOMMENDATION.** Implement a small generic Windows credential primitive beneath typed adapters. Add separate namespaced records for a future Copilot backend refresh/session token and device key. Do not serialize ChatGPT and backend credentials into one record. The existing ChatGPT store can inform chunking/error handling, while TOTP demonstrates a minimal typed adapter.

## Startup call path

`neptun_app.main` constructs `QApplication`, `SessionController`, `MainWindow`, Moodle controllers, browser login, synchronized coordinator and keepalive, then schedules Neptun and Moodle authentication. It does not configure an AI client.

`MainWindow` constructs all tabs. `attach_login` constructs `PlanningController`; imports of `agents`, `AsyncOpenAI`, and model configuration occur only inside `planner.runtime.run_chat`. `_attach_academic` constructs `MaterialsService` and `LectureNoteController`; lecture pipeline/auth imports occur inside default factories and worker execution.

**CODEBASE FACT.** Missing ChatGPT auth and missing API key do not break ordinary application startup. Missing Plan configuration fails when chat reaches `run_chat`. Missing ChatGPT authorization is detected by lecture-note preflight. Missing API key is likely discovered only when the transcription client is created/called, after the user starts the composite pipeline.

**INFERENCE.** The current lecture-note preflight checks ChatGPT before constructing/running the pipeline, but does not separately expose API-transcription availability. A user can connect ChatGPT and still fail at transcription because the local API key is absent.

## Minimal optional-AI insertion points

- App-level: construct a lightweight `AICapabilityService` with no provider connection side effects.
- Plan: query it in `PlanningController.request('chat')` before starting `PlanningWorker`.
- Materials: query composite lecture-note requirements in `LectureNoteController.start`; keep all acquisition controls independent.
- Connection UI: expose ChatGPT and Copilot API/backend states centrally, while each feature asks for feature capability rather than provider names.

Relevant startup tests: `startup_auth_check.py`, `ui_smoke_check.py`, `planning_check.py`, `materials_lecture_notes_check.py`.
