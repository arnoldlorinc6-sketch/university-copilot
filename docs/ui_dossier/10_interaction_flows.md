# Interaction flows

Legend: `[U]` user decision, `[A]` automatic, `[BG]` background worker, `[GATE]` consequential confirmation, `[EXT]` external dependency.

## Register

```text
[U] Load catalogue / choose term + category (+ curriculum/semester/query)
  → [BG][EXT Neptun API] search subjects
  → [U] expand subject and choose required Elmélet/Gyakorlat courses
  → [A] add complete subject as one queue unit
  → [U] order queue and choose future local trigger
  → [U] Preflight / review
  → [BG][EXT Neptun API] refresh exact live IDs/status; no writes
  → blocked: [U] correct and repeat
  → valid: modeless review
  → [GATE][U] authorization dialog: exact queue/time/warnings
  → armed countdown (Disarm remains available)
  → [BG][EXT Neptun API] final validation + ordered writes
  → modeless per-subject success/stopped report
```

## Academic

```text
[A on activation][BG] registered terms/subjects from bounded Neptun reads
  → [U] select subject
  → [BG] Calendar classes for current week
  → [BG][EXT Moodle] enrolled-course list
  → [A] unique normalized-name binding OR [U] manual binding
  → [BG][EXT Moodle] assignments for confirmed course
  → classes table + tasks table + independent source statuses
```

Binding changes invalidate dependent reads by revision. Neptun and Moodle failures are isolated.

## Materials retrieval

```text
[A on activation] registered subjects + shared binding status
  → [A/BG] Neptun export interval or saved fallback
  → [A/BG] bounded Calendar timeline
  → [U] subject + week/topic + optional occurrence
  → [U] Search / refresh metadata
  → [BG][EXT Moodle] inspect metadata only
  → [U] inspect/select slide and recording candidates
  → [A] restore matching local verified artifacts if present
  → [U] Retrieve selected
  → existing files? [U] Yes replace / No reuse / Cancel
  → [BG][EXT Moodle/Kaltura] download and encode/publish components
  → local artifact list → [U] Open or Reveal
```

## Lecture-note workflow

```text
[A] downloaded PDF + every audio part become defaults
       OR
[U] Choose local PDF and/or multiple local audio files
  → [U] optional combined Reset to downloaded files
  → [U] Transcribe
  → [A] validate types/existence/duplicates
  → auth missing? [U][BG] Connect ChatGPT, then Transcribe again
  → [BG] prepare/extract slides
  → [BG][EXT transcription provider] transcribe audio (cached when valid)
  → [BG][EXT reasoning provider] text alignment
  → [BG][EXT reasoning provider] visual fallback for ambiguity
  → [BG][EXT reasoning provider] extract/deduplicate notes
  → [BG] deterministic annotation + QA
  → annotated PDF in separate local output directory
  → [U] Open annotated PDF
```

Failures stop at the named stage and preserve earlier completed cache artifacts. Inputs are never overwritten.

