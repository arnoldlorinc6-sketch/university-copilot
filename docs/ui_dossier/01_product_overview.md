# Product overview

University Copilot is a Windows desktop companion for a Semmelweis student. It hosts the real Neptun and Moodle sites alongside a native workspace that reads the student's authenticated data, helps construct plans, and manages local study artifacts. It is not a replacement web client: browser surfaces remain available and preserve their own pages/profiles.

## User goals

- Keep the embedded Neptun browser and the independent Neptun API session alive during an intentional session.
- Turn live subject/course facts into weekly schedule alternatives.
- Build, review, and explicitly authorize an ordered Neptun registration queue.
- See registered subjects, joined Neptun Calendar classes, and Moodle assignments by subject.
- Find, download, reopen, and process lecture slides/recordings.
- Produce an annotated slide PDF from a slide deck and multipart audio without overwriting source files.

## System roles

| System | Role |
|---|---|
| Embedded Neptun | Normal interactive Neptun site in its own `QWebEngineProfile`; one side of coordinated login and keepalive. |
| Neptun API agent | Independent `requests.Session`; live catalogue, registration, Calendar, and training reads. |
| Embedded Moodle | Normal Moodle/Shibboleth site in a separate persistent browser profile. |
| Moodle backend | Independent backend session/client used for enrolled courses, assignments, and material acquisition. |
| Copilot UI | Native Qt orchestration, choices, confirmations, sanitized states, local files, and results. |
| Lecture-note pipeline | Standalone staged pipeline for slide extraction, transcription, text/visual alignment, notes, PDF annotation, QA, and cache reuse. |

## Areas

```text
Copilot
├─ Keepalive — maintain and verify both Neptun contexts
├─ Plan — compare A/B/C weekly schedule options
├─ Register — build and explicitly arm a registration queue
├─ Academic — subject-centred classes, Moodle binding, and tasks
└─ Materials — discover/download files and create lecture notes
```

## Automatic versus confirmed work

Automatic: startup authentication attempts, harmless verification reads, live catalogue/Calendar/Moodle reads, unique name-based Academic binding, local cache restoration, background download/encoding, and staged note processing after the user presses **Transcribe**.

User decisions: TOTP entry, planning context, planning request, plan approval, saving to Register, subject/course choices, Moodle binding when ambiguous, material candidate selection, replacement of existing downloads, local file overrides, and ChatGPT connection when required.

Consequential gate: Neptun registration writes occur only after a fresh preflight for the exact queue/time and a separate authorization dialog. Execution is ordered, stops on first error, has no automatic retry, and has no rollback.

