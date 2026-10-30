# Lecture-note pipeline

This package is an independently runnable content-understanding prototype inside the University Copilot repository. It accepts ordinary files only: one lecture PDF and chronological local audio files. It imports no Copilot UI, Academic, Materials, Neptun, Moodle, controller, session, or binding modules.

The prototype extracts slide text, splits audio into deterministic overlapping windows, transcribes each window, aligns timestamped speech to slides, and produces short Hungarian notes containing only useful lecturer additions supported by transcript evidence.

## Setup

Use Python 3.12 and install the repository requirements:

```powershell
python -m pip install -r requirements.txt
```

The pipeline discovers FFmpeg and FFprobe in this order: explicit TOML paths, `FFMPEG_PATH` / `FFPROBE_PATH`, `PATH`, then an existing user-local Gyan FFmpeg WinGet package. Every executable must pass its own `-version` check. Set `OPENAI_API_KEY` in the environment or the repository `.env`; the key is read by the OpenAI SDK and is never written to artifacts or logs.

Transcription intentionally remains on the paid OpenAI API `gpt-transcribe` file endpoint. Alignment, selective visual fallback, and notes use `gpt-5.6-sol` through ChatGPT-plan-backed Responses by default. The paid API reasoning provider remains available through an explicit override. Both providers use strict JSON Schema outputs.

## ChatGPT-plan sign-in

The Phase 5B backend reasoning adapter is an explicit development injection, not
the default pipeline provider. Legacy direct API reasoning and API fallback now
require `UNIVERSITY_COPILOT_BUILD_MODE=development` and
`UNIVERSITY_COPILOT_ALLOW_DIRECT_REASONING=1` in addition to selecting that provider
or fallback in configuration. Default ChatGPT reasoning is unchanged. See the
[Phase 5B guide](../docs/ai_architecture_audit/18_phase5b_backend_reasoning.md).

Sign in once before the first default run:

```powershell
python -m lecture_note_pipeline authenticate
```

The OAuth flow uses loopback PKCE and requests direct ChatGPT-plan inference permission. Access and rotating refresh tokens are stored in Windows Credential Manager. The local registration file contains only the stable host ID and issued public client ID. Access tokens refresh automatically; a browser opens again only when no reusable authorization exists or refresh fails.

To remove the locally stored tokens:

```powershell
python -m lecture_note_pipeline clear-auth
```

## Run

Audio order is the order supplied on the command line:

```powershell
python -m lecture_note_pipeline run `
  --slides lecture.pdf `
  --audio audio_001.mp3 audio_002.mp3 audio_003.mp3 `
  --out output/lecture_01
```

`--reasoning-provider openai_api` selects paid API reasoning. The default is
`chatgpt_plan`. Paid fallback after a plan error is disabled unless
`--allow-paid-api-fallback` is explicitly supplied. `--reasoning-model` must name
a Sol model in the signed-in account's current model catalog.

After notes have been reviewed, create a widened reference-style PDF without any API call:

```powershell
python -m lecture_note_pipeline annotate `
  --slides lecture.pdf `
  --notes output/lecture_01/notes.json `
  --out output/lecture_01
```

Use `--config lecture_note_pipeline/config.example.toml` to customize settings. Provider and model are part of reasoning cache fingerprints; changing them keeps the transcription cache reusable. `--force-transcribe`, `--force-align`, and `--force-notes` rerun one stage; `--force-all` also re-extracts slides. A later failure leaves completed earlier JSON artifacts reusable.

## Outputs and review

- `slides.json`: page text, normalized text, character counts, sparse-page status.
- `transcript.json`: one evidence segment per local audio window, with local and lecture-global timing.
- `alignment.json` and `alignment_review.md`: aligned, probable, ambiguous, and unassigned speech.
- `alignment_reconciliation.json`: bounded chunk windows, overlap disagreements, and final decisions.
- `notes.json` and `notes_review.md`: compact Hungarian additions with segment/time evidence.
- `usage.json`: request counts, audio duration, models, returned token usage, and cache hits.
- `annotated_slides.pdf`, `annotation_layout.json`, `annotation_qa.json`, and
  `annotation_review.md`: deterministic right-column PDF notes, provenance, and QA.

Review `alignment_review.md` before trusting the notes, especially ambiguous and unassigned speech. Then review every note against its cited transcript window and the corresponding slide.

Text-first alignment remains the primary path. A bounded visual fallback may render only a
suspicious local gap, sparse image-heavy page, or ambiguous transition. Recovered records are
marked `visual_fallback`, and each visual decision has its own content-addressed cache and usage.
Text alignment uses deterministic nine-segment chunks with two-segment overlap and six-to-ten
candidate slides with at least two-slide overlap. Reconciliation preserves every transcript
segment exactly once and marks unresolved slide-boundary disagreements as ambiguous.

## Current limits

- Sparse/image-only pages are marked; global OCR is not attempted.
- Window boundaries are deterministic rather than model timestamps. Overlaps remain separate evidence segments and are not blindly concatenated.
- Model quality must be assessed on a manually supplied real lecture.
- PDF annotation is deterministic and makes no model or API call.
- API transcription is intentional for baseline validation; local Whisper comparison is later work.
- Copilot/Materials integration, GUI work, and Moodle/Neptun access are outside this milestone.
# Production routing (Phase 7)

Default adapters now use the authoritative AI runtime: backend transcription,
ChatGPT-first reasoning, or explicitly selected API-only lecture reasoning.
Paid fallback is OFF by default and requires stored consent in the desktop's
**AI settings**. Legacy provider/fallback CLI selectors do not override consent.
Caching, prompts, schemas and annotation behavior are preserved. See the
[routing runbook](../docs/ai_architecture_audit/20_phase7_authoritative_routing_pilot_ux.md).

