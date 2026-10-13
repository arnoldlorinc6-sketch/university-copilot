# Materials

## Purpose

Materials finds lecture slides and recordings for a registered subject/date, restores already downloaded artifacts, retrieves selected candidates, and feeds downloaded or user-chosen files into the lecture-note pipeline.

## Current layout

The entire tab is a scroll area. From top to bottom:

1. Term and Subject selectors plus **Load registered subjects**.
2. Dates/topic selector, conditional lecture occurrence selector, and **Load date ranges**.
3. Binding/range summary; manual Moodle binding controls appear only for ambiguity/error or explicit “Change linked Moodle course…” action.
4. Full-width **Search / refresh metadata**.
5. Parallel Slides and Recording group boxes, each with status, candidate selector, owning container/match/date evidence.
6. **Retrieve selected** and **Cancel**.
7. Operation message and progress text.
8. Local artifact list with **Open** and **Reveal in folder**.
9. “Lecture transcription / notes” group: read-only PDF path + **Choose PDF…**; multipart audio list + **Choose audio…**; **Reset to downloaded files**, conditional **Connect ChatGPT**, **Transcribe**, **Open annotated PDF**; status and indeterminate progress bar.

## Retrieval workflow

Activation loads registered terms/subjects, resolves shared Academic bindings, determines a Neptun Calendar export interval (or saved fallback), reads Calendar in bounded windows, and creates week choices. The user can choose a specific occurrence or “All lectures this week”; **Undated / topic materials** bypasses date matching.

**Search** requires a selected subject, confirmed binding, date/topic target, authenticated Moodle backend, and no active operation. Search inspects metadata only. Results can independently be found/empty/unsupported for slides and recording. Candidate evidence explains why it matched.

Selecting a candidate checks the local catalog. Existing hash-verified files appear immediately and the card says **Already downloaded**. **Retrieve selected** is enabled when at least one supported candidate is selected. If selected components already exist, a Yes/No/Cancel dialog asks whether to replace them: Yes replaces, No reuses/skips existing, Cancel aborts. Retrieval runs through the Moodle owner session, supports cancellation, publishes components independently, and can preserve downloaded slides if audio is cancelled/fails.

The artifact list shows all published files, including every audio chunk and duration. **Open** opens the selected file; **Reveal in folder** opens its directory. Both revalidate ownership/hash first and show a warning rather than open a missing/changed file.

## Lecture-note input model

`LectureNoteInputState` separates:

- downloaded PDF default;
- downloaded audio tuple defaults;
- selected PDF;
- selected audio tuple;
- independent manual-PDF and manual-audio override flags.

When lecture context changes, overrides reset to new defaults. When the same context receives refreshed downloads, each non-overridden side updates while its manually overridden counterpart remains. Downloaded multipart audio is selected together and naturally ordered when filenames share a numbered stem. Ordinary manually selected filenames retain file-picker order.

**Choose PDF…** accepts one PDF. **Choose audio…** accepts multiple MP3/M4A/WAV/FLAC/OGG/AAC/MP4 files. **Reset to downloaded files** is one combined action restoring both defaults. Validation occurs on **Transcribe** and reports missing PDF/audio, unsupported types, duplicates, or missing files.

## Lecture-note processing

**Transcribe** starts a dedicated `QThread`; duplicate starts are blocked. Inputs are never overwritten. Output lives in a readable subject/date lecture-notes directory and the generated file is `annotated_slides.pdf`.

Visible stages, in order:

1. Preparing slides
2. Transcribing recording
3. Aligning lecture
4. Checking visual ambiguities
5. Extracting notes
6. Creating annotated PDF
7. Done

The status appends “using cached result” when reported for a reused stage. The progress bar is indeterminate while busy. Input selectors, reset, and Transcribe disable while processing. If ChatGPT plan authentication is required, the sanitized status becomes **Connect ChatGPT to continue**, and **Connect ChatGPT** appears; authentication runs off-thread and then asks the user to press Transcribe again. Other failures identify the failing stage while hiding raw exception bodies. On success, the full output path is displayed and **Open annotated PDF** enables.

## State details

- No subject/target/binding: search disabled with corrective status.
- Searching: selectors disabled, Cancel enabled, metadata message visible.
- No materials: cards show their sanitized result state and no candidate.
- Slides only / recording only / both: independent candidate controls; any supported selection can be retrieved.
- Retrieving: stage text can show resolving/downloading slides/downloading recording/encoding audio/local snapshot, with seconds or MB where available.
- Local artifacts ready: output list and open/reveal actions.
- Manual override: selected path/list changes; defaults remain available for reset.
- Processing/cached/auth-required/failure/complete: controlled by `LectureNoteController` as above.

## Hard preservation rules

Independent sessions, no raw authentication material, metadata search before download, explicit replacement dialog, cancellation, artifact validation, all audio parts, independent overrides, combined reset, nonblocking pipeline, stage-specific errors, cache reuse, source preservation, and annotated-output access must survive.

