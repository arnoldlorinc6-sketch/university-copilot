# 03 — Materials and Plan boundaries

## Materials capability split

### Deterministic/non-AI path

1. Subject, term, week and lecture selection: `MaterialsService` in `materials/service.py`, fed by `AcademicService` bindings/calendar data.
2. Moodle lookup and candidate resolution: `materials/discovery.py`, `evidence.py`, `linked_sources.py`, `range_reader.py`, `timeline.py`.
3. Download and local caching: `materials/worker.py`, `acquisition.py:acquire`, `artifacts.py:ArtifactStore`.
4. Recording resolution and FFmpeg segmenting: `materials/acquisition.py:recording_files`, `segment`, `run_process`; Kaltura/browser support remains university-data acquisition, not AI.
5. Local open/reveal: `companion/materials_view.py:_open`.
6. PDF annotation after notes already exist: `LectureNotePipeline.annotate` → `annotation.annotate_pdf`; deterministic layout and QA.

The non-AI/AI handoff is `materials.lecture_notes.LectureNoteController.start`. Its input is exactly `LectureNoteInputs(pdf: Path, audio: tuple[Path,...])`; it chooses a local output directory and starts `_LectureNoteWorker`.

### AI path

`_LectureNoteWorker.run` creates `LectureNotePipeline` and runs these stages:

- local slide extraction;
- API transcription;
- reasoning-provider text alignment;
- optional reasoning-provider visual fallback;
- reasoning-provider note extraction;
- local PDF annotation.

The cross-stage contracts are `SlidesDocument`, `TranscriptDocument`, `AlignmentDocument`, `NotesDocument`, and `UsageDocument` in `lecture_note_pipeline/models.py`. They are durable JSON artifacts with fingerprints, so provider migration can preserve deterministic inputs and already completed stages.

**RECOMMENDATION.** Introduce AI-unavailable state at `LectureNoteController.start`/`_default_pipeline`, before creating the worker. Keep discovery/download controls enabled. The UI's `Create lecture notes` card can show which required capability is missing. Do not gate `MaterialsService` or the entire Materials tab.

## Plan flow

1. `companion/plan_view.py:PlanView` collects term, semester, group, and conversational preferences; A/B/C calendars and approve/save remain UI actions.
2. `planner/controller.py:PlanningController.request` creates/reuses `PlanningSession` and starts `PlanningWorker`.
3. Terms/context operations are deterministic. For chat, `PlanningSession.prepare_message` first resolves context locally. Only an unresolved conversational request reaches `planner.runtime.run_chat`.
4. The Agents runner may call six tools from `build_tools`: list terms, mandatory subjects, subject search, course lookup, registered timetable, and deterministic schedule evaluation.
5. `PlanningSession.evaluate_schedule` and `planner.engine.evaluate` enforce course/group/time rules and generate ranked candidates. The model explains results but does not approve or save.
6. `PlanningController.approve` records explicit UI approval. `save` calls `PlanningSession.queue_payload` and the bound `RegisterView.add_planned_subjects`; no Neptun write occurs at this handoff.

**CODEBASE FACT.** The screen can still render context fields, existing chat/history, calendars, deterministic candidates, and approval state without a model. Natural-language interpretation and explanation generation cannot proceed.

**RECOMMENDATION.** Gate at `PlanningController.request(operation='chat')` immediately before `planner.runtime.run_chat`. Keep `terms`, `context`, calendar rendering, approval, and saved deterministic results available. The capability service should replace the current generic “Check OpenAI configuration” failure with an explicit setup/connection state.
