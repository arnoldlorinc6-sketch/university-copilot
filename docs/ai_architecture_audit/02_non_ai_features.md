# 02 — Non-AI features

| Feature | Zero model dependency | Startup/config coupling | Evidence |
|---|---|---|---|
| Neptun API and embedded-browser login | Yes | Requires university credentials, network, and TOTP/manual security controls; no AI | `neptun_session.py`; `companion/browser_login.py`; `companion/login_coordinator.py`; `login_integration_check.py`; `synced_login_check.py` |
| Moodle backend and browser login | Yes | Reuses university credentials through independent sessions/profiles; no AI | `moodle_acquisition/auth.py`; `companion/moodle_connect.py`; `companion/moodle_controller.py`; `moodle_auth_check.py` |
| TOTP import, storage, automatic login | Yes | PyOTP/OpenCV/ZXing and Windows Credential Manager only | `totp/`; `companion/totp_enrollment.py`; `totp_import_check.py`; `totp_enrollment_check.py`; `totp_auto_login_check.py` |
| Keepalive | Yes | Requires authenticated Neptun API/browser; no AI imports | `companion/keepalive.py`; `companion/browser_keepalive.py`; `keepalive_check.py`; `browser_keepalive_check.py` |
| Register and scheduled/preset registration | Yes | Requires authenticated Neptun session and explicit review/arming; no AI | `companion/registration*.py`; `companion/preset_controller.py`; `registration_check.py`; `preset_check.py` |
| Academic | Yes | Requires Neptun and/or Moodle reads. Each side can fail independently. | `academic/service.py`; `companion/academic_view.py`; `academic_check.py`; `registered_courses_check.py` |
| Materials discovery and download | Yes | Requires Academic binding/Moodle session and local FFmpeg/Playwright where applicable. No AI client. | `materials/discovery.py`, `service.py`, `worker.py`, `acquisition.py`, `artifacts.py`; `materials_check.py` |
| Local file reveal/open and deterministic annotation | Yes | Local filesystem/Qt and PyMuPDF only | `companion/materials_view.py:_open`; `lecture_note_pipeline/annotation.py:annotate_pdf`; annotation tests |
| Deterministic Plan facts/evaluation/approval handoff | Yes | Requires Neptun data but not a model. Conversation orchestration is AI-dependent. | `planner/service.py:PlanningSession`; `planner/engine.py:evaluate`; `planning_check.py` |

## Accidental coupling

**CODEBASE FACT.** `MainWindow.attach_login` accesses `coordinator.api.planner`, which constructs `PlanningController` and imports planning state code, but `planner.runtime` imports Agents/OpenAI only inside `run_chat`. Missing AI credentials therefore do not break startup.

**CODEBASE FACT.** `MainWindow._attach_academic` always constructs `MaterialsService`, which constructs `LectureNoteController`; the pipeline, ChatGPT auth, and OpenAI SDK clients are imported/created lazily in its worker/default factories. Materials discovery/download remains usable without AI.

**INFERENCE.** Python package installation still includes AI dependencies globally (`openai-agents`, `openai`, `pydantic`) even though runtime startup is lazy. This is packaging coupling rather than feature-runtime coupling.

**RECOMMENDATION.** Keep all non-AI controllers independent of an AI service object. Inject a capability/status service only into Plan and the lecture-note subsection, and ensure missing optional AI packages can be represented as unavailable rather than causing module import failure.
