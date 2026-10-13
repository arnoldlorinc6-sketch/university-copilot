# Materials v0.1

Materials is the fifth Copilot tab, alongside Keepalive, Plan, Register and Academic. It uses the existing registered-subject inventory, the same confirmed BindingStore instance, and the existing Neptun/Moodle owners. No additional login client or Requests session is created.

## Using it

1. Sign in normally and open Copilot → Materials. Load registered subjects and choose the term/subject.
2. Moodle links are saved automatically when exactly one course name matches the Neptun subject after removing parenthesized text and ignoring letter case. If several courses match, choose using the subject-specific picker in Materials or Academic. Existing saved links are preserved.
3. Calendar browsing dates load automatically from Neptun after the registered subjects load. **Load date ranges** retries or refreshes that read. The selector shows date ranges, without claiming official teaching-week numbers. If the read fails, an existing user-confirmed range can be used as an explicitly labeled fallback; no dates are invented.
4. Choose any past/current/future week, optionally a concrete lecture, or **Undated / topic materials**.
5. Click **Search / refresh metadata**. This performs bounded read-only discovery and never downloads lecture media.
6. Review the independent slide/recording choices. Exact supported matches may be preselected; ambiguous/undated candidates require explicit choice. Click **Retrieve selected**.
7. Open or reveal the resulting original-format slide and ordered MP3 chunks. Local outputs survive restart; repeating retrieval verifies and reuses the local snapshot rather than downloading it again.

An explicit search re-inspects source metadata. Cached files are snapshots, not a claim that the remote content can never change. A corrupt/missing cached component is not accepted as valid; existing damaged published directories are preserved rather than overwritten.

### Automatic Moodle linking

Normal binding controls disappear for linked subjects. The linked course remains visible; right-click that label and select **Change linked Moodle course…** to make an explicit correction. Unresolved or unavailable mappings show a manual picker only for that subject.

Automatic matching removes all parenthesized annotations from both names and ignores case, spacing and punctuation. For example, `orvosi kémia` matches `ORVOSI KÉMIA (2026/27/1)`. Parenthesized year, faculty, language and other annotations do not filter candidates. Accents, Roman numerals and qualifiers outside parentheses remain significant. It never translates names or picks the nearest-looking title. Conflicting subject data, multiple matching courses and contested course destinations still require manual choice.

Automatic records carry `automatic_name_v1` provenance; manual choices keep `user_confirmed`. Both use the same existing binding store, and neither existing manual nor automatic records are silently remapped. Academic and Materials share updates even when Materials is opened first. Loading subjects, empty inventories, failed reads and an unreadable binding store now have distinct messages instead of “No confirmed Moodle binding.”

## Semester-boundary decision

Read-only inspection of the deployed Calendar client established the request contract for `Calendar/GetExportTermInterval`: `startingDate` and `endingDate`, supplied from the displayed Calendar range, rather than term/training IDs.

A live request returned **September 1, 2026–January 31, 2027**. This is now used as automatic **browsing bounds**, with `export_term_interval` provenance, not as authoritative teaching dates. The adapter asks for the interval containing a point in the selected academic half (September 1 or February 1 derived from the term label), validates the server response, and never uses that query point as a fallback bound. The endpoint accepts dates rather than term/training GUIDs; cache scope includes authentication generation, selected term identity and the dynamically read active training. Logout invalidates the reader. Invalid, missing or incompatible results leave the range unavailable, or use a labeled previously confirmed fallback.

Fresh correction validation loaded 22 date ranges automatically, from September 1–6 through January 25–31, plus the Undated / topic choice. All six bounded Calendar windows completed. No manual start/end input is present in the normal UI.

Calendar composition uses paced windows of at most 28 days through the unchanged CalendarReader. Coverage records distinguish complete, partial, failed and unloaded windows. Cache keys include generation, training, term and range. Same-day lecture occurrences retain their separate times and identities.

## Discovery and acquisition boundaries

- Structured course state, Topics/Tiles fragments, existing date parsing and wrapper resolution are reused. Hidden/unavailable activities are excluded. A dated search prefers explicit lecture areas; topic mode also exposes thematic material.
- Dates are deterministic evidence, never LLM inference. Wrapper resolution and explicit source-course-year filename enrichment precede matching. All resolved sibling dates contribute to a narrow lecture-container association before target filtering, so out-of-week recordings receive their own container date before exclusion. Broad sections/folders never share a sibling date. Lecture numbering alone does not establish a week. Full conflicting dates remain manual; a reused recording's year alone does not invalidate a current teaching association.
- Visible lecture URL modules may establish a bounded source edge to one explicit same-origin folder/resource destination. The adapter verifies destination-course identity, module membership and visibility, including section ancestors, through read-only metadata. It enumerates only that destination, with at most four linked edges per bounded Search. Original bindings are unchanged. Enrolled/source course identities, source-link and destination-module IDs remain separate in candidate provenance. Unknown, hidden, externally hosted, signed or unvalidated destinations remain unresolved. Unsupported `kalvidres` wrappers remain unresolved.
- Terminal filenames, child module IDs, full safe date provenance, direct/inherited association and source-edge metadata explain candidates without exposing URLs or authenticated pages. YYMMDD filenames use the source course's explicit academic year; never the system year or selected Neptun date. Filename time suffixes and A/B groups are not mapped automatically.
- Selected occurrence start/end, course identity/code/type and same-day count are retained in `MaterialTarget`. Date-only evidence cannot automatically distinguish multiple lectures on the same date. The component reducer is unchanged; genuine alternatives remain manual/ambiguous.
- Slides and recordings are independently optional. Failed/cancelled audio preserves a successfully published slide. Neither found, one component, both components and manual ambiguity are distinct from read failures.
- The Moodle owner serializes material jobs with its other reads. Workers expose immutable sanitized DTOs; raw resource objects remain owner-private. Selection, binding, logout and generation changes cancel/reject stale work.
- File downloads use guarded same-origin pluginfile redirects, byte limits, cancellation, private staging and atomic publication. Published components have deterministic identities and size/SHA-256 checks.
- Kaltura uses the existing separate Playwright/Edge manifest capture and one fresh-manifest retry on playback expiry. Signed manifests remain in memory and are not persisted/logged. No cookies are bridged between contexts.
- Materials audio uses one encode/segment pass: MP3/libmp3lame, 96 kb/s, mono, 44.1 kHz, consecutive target 900-second segments, reset timestamps, no overlap. Existing standalone bundle/audio behavior remains unchanged.

Artifacts live under `%LOCALAPPDATA%\UniversityCopilot\Materials`. Safe readable filenames include a short stable identity. Only validated application-owned files can be opened/revealed. Old private staging is cleaned separately from published outputs.

## Recording prerequisites

The current host has FFmpeg/ffprobe installed outside PATH; Materials discovers the existing WinGet installation without modifying PATH. Explicit executable overrides are also supported: `MATERIALS_FFMPEG` and `MATERIALS_FFPROBE`.

**Playwright is not installed in the host Python environment.** The optional [requirements-kaltura.txt](requirements-kaltura.txt) records the supplied package's dependency range. When ready to enable Kaltura retrieval, install it deliberately with:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-kaltura.txt
```

Microsoft Edge must also be installed. No dependency installation or PATH modification was performed in this patch. Missing recording dependencies do not prevent slide retrieval. Entries requiring independent interactive playback are reported as unavailable; security controls are not bypassed.

## Validation

- 72 focused offline/synthetic Materials tests, including real FFmpeg generation of 902 seconds of silence: two consecutive chunks of approximately 900 and 2 seconds, Unicode filenames, cancellation and cleanup, independent component failures, cache verification, source isolation, visibility, date matching and same-day ambiguity.
- 152 imported Moodle acquisition tests passed.
- 318 existing Academic, RegisteredCourses, CalendarReader, Moodle authentication/assignments, Planner, Register, preset and keepalive tests passed.
- 75 existing shell/browser/parallel-auth/startup/synced-login/keepalive/subject-lookup checks passed with local fixture-server access. The shell provenance test now includes the two explicitly documented helper patches; original upstream hashes remain unchanged.
- 6 existing UI smoke checks passed.
- Targeted application compileall completed.
- Live read-only Biophysics search for September 14–20 found the second lecture's PDF, matched its recording through the owning lecture container, and retained other undated recordings as explicit choices.
- One live **1,741,252-byte PDF** was downloaded, hash-verified, then reused from cache on the final check. No second lecture was downloaded.
- Live Kaltura acquisition was correctly blocked by `dependencies_playwright`; live HLS-to-chunks validation therefore remains pending. The real synthetic encoder test and fixture manifest/retry tests passed. No lecture video/audio was downloaded during validation.

Evidence: [sanitized live results](debug/materials_live_validation.json), [synthetic UI preview](debug/materials_ui_preview.png), and [focused checks](materials_check.py). The live PDF is under `debug/materials_validation_artifacts/`, separate from normal user artifacts. Temporary validation code was removed.

Production changes are confined to the new Materials package/view, host tab/owner integration, and optional hooks in the existing download/manifest helpers. Planner, Register, Academic behavior, assignment extraction, CalendarReader, Neptun authentication and keepalive implementations were not changed.
