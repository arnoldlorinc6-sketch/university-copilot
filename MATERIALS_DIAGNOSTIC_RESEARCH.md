# Materials diagnostic research

Research date: 2026-09-29. Recommendation: add a separate fifth **Materials** tab, using a semester-wide **week/date-range selector**, with concrete lecture occurrences available when needed and an explicit undated-materials fallback. Discover slides and recordings independently. Reuse the acquisition primitives, but do not use the existing all-or-nothing lecture bundle workflow unchanged.

This was research only. No production code or tests were changed, no registrations or Moodle content were modified, and no lecture media was downloaded. Fresh authenticated probes used existing application owners after normal sign-in. They read four Moodle course inventories, one Tiles fragment, registered courses, and four bounded Calendar windows. Read-only Moodle AJAX operations use HTTP POST; no write operations were invoked. No raw authenticated pages or authentication material were saved.

Evidence:

- [Sanitized live metadata](debug/materials_research_live.json): fresh Moodle and Neptun probes, both complete.
- [Synthetic audio result](debug/materials_audio_probe.json): local generated silence, not a lecture download; temporary audio removed.
- Current source inspection: establishes implemented capabilities, not fresh end-to-end success for every path.
- Existing standalone acquisition documentation and bundle metadata: historical evidence, explicitly distinguished below from fresh live probes.

## 1. CURRENT REUSABLE COMPONENTS

“Reusable” below means retain the working logic. It does not mean every synchronous standalone function can safely be connected directly to a Qt button.

| Component | Input → output contract | Current readiness / coupling | Materials adaptation |
| --- | --- | --- | --- |
| `companion/moodle_controller.py`, `MoodleSessionController` | Login/read requests → sanitized state and ticketed worker results | Existing host owner of its private client/session; serializes reads with authentication/reset | Add owner-managed material operations, cancellation and generation checks. Never hand its Requests session to the view or a new independent controller. |
| `moodle_acquisition/client.py`, `MoodleClient.list_courses()` | Authenticated client → `Course` objects | Existing login verification/discovery; dashboard/home HTML discovery is not proof of exhaustive enrollment | Reuse discovered courses and confirmed bindings. Do not log in through the standalone CLI. |
| `MoodleClient.inspect()` | Course ID → `Course`, `LectureArea[]` | Working HTML discovery, but lecture-keyword gate misses topic-only courses | Combine structured course state with existing parsing; absence of a recognized area must not mean absence of materials. |
| `MoodleClient.tile_fragment()` | Area with section/context IDs and course HTML → Tiles HTML | Existing verified `format_tiles/get_cm_list` request; accepts a restricted read-AJAX callback | Reuse through the existing safe transport pattern, fetching only selected visible areas. |
| `MoodleClient.list_lectures()`; `parsing.areas()/lectures()/resource()` | Course/area or HTML → grouped lectures and classified resources | Existing Topics/Tiles/folder handling; synchronous, format dependent | Reuse grouping and classification, adding host cancellation/read budgets and support for undated candidates. |
| `assignment_transport.py`, `AssignmentTransport` | Owned authenticated client + allowlisted reads → validated responses | Existing constrained read boundary used successfully for this research | Reuse its approach for course state/Tiles reads. Do not expose raw responses through UI signals. |
| `resolution.py`, `ResourceResolver` | Resource wrappers → terminal resources with merged evidence | Existing resource, URL, folder and subsection traversal, cycle detection/cache; defaults depth 10/resources 500 | Use a much smaller per-search request budget, cancellation and visibility gating. Unsupported wrappers remain explicit. |
| `dates.py` | Titles/filenames/container context → `DateEvidence` and diagnostics | Strict date parsing, ambiguity/conflict handling and course-year constraints | Reuse. Do not turn lecture numbers, upload years or resource order into dates implicitly. |
| `lecture_resolver.py` selection helpers | Candidates and date/selection criteria → unique selection or structured ambiguity | Useful selection primitives, but `ResolvedLecture`/`resolve_lecture()` require both slides and recording | Reuse independent resource selection; introduce optional slide/recording results at the Materials boundary. |
| `download.py`, `download_file()` / `safe_filename()` | Session used inside its owner + approved Moodle file URL → local file | Streaming download, HTML/login rejection, collision avoidance and partial cleanup; synchronous | Add cancellation, progress, byte/disk limits and strict redirect checks in the acquisition boundary. Use private staging. |
| `kaltura.py`, `extract_entry_id()` / `capture_manifest()` / `acquire_kaltura_audio()` | Stable Kaltura page/entry → transient HLS URL → MP3 | Existing independent Playwright/Edge capture and FFmpeg path; historically exercised | Retain manifest resolution. Add chunk-output mode, cancellation/progress and dependency checks, keeping signed URLs private and ephemeral. |
| `audio.py`, `encode()` / `duration()` / `segment_plan()` / `segment_audio()` | Local recording/audio → normalized MP3 segments and timing metadata | Existing FFmpeg/ffprobe support; default 900-second stride with 5-second overlap | Introduce an explicit consecutive-chunks policy. Existing behavior is not exactly the requested sequential 15-minute packaging. |
| `bundle.py`, `create_bundle()` | Complete resolved lecture → atomically published directory + metadata | Private staging, safe publication and provenance already implemented; standalone defaults and both-or-nothing semantics | Reuse staging/publication ideas and primitives; new orchestration must allow either component and preserve successful slides if audio fails. |
| `models.py`, `errors.py` | Acquisition records/errors → typed objects / `ResolutionError` | Useful source metadata and error codes, but mutable metadata/candidate dictionaries are not a sanitized UI contract | Project into immutable allowlisted Materials DTOs. Do not forward arbitrary metadata or `as_dict()` output blindly. |
| `academic/bindings.py`, `BindingStore`; registered-course source adapter | Term + subject → confirmed Moodle binding / registered inventory | Existing persistent subject-centric source of truth | Reuse the store/model boundary, not Academic widget state. Materials remains a sibling tab. |
| `companion/calendar_api.py`, `CalendarReader` | Existing Neptun access + generation + bounded date range → dated class events | Existing bounded reader, cache and auth handling | Compose paced semester windows outside the reader; retain the current reader and session architecture. |

The CLI in `moodle_acquisition/__main__.py` creates its own client/login. It is unsuitable as a host integration mechanism. Programmatic acquisition must run under the existing Moodle owner. The Kaltura capture browser is already a separate context; do not transfer Moodle/Neptun cookies into it.

## 2. REPRESENTATIVE MOODLE COURSE STRUCTURES

Fresh discovery returned 12 course links. Four courses were inspected: both currently confirmed bindings plus two structurally useful discovered courses. No binding was changed.

| Course | Fresh structure | Slide / recording evidence | Deterministic mapping and limits |
| --- | --- | --- | --- |
| **Orvosi biofizika I.**, 13092 — bound | Topics; 15 sections, 62 modules. `Előadások` parent section 5799; numbered lecture subsections 7570, 8009, 8775, 9413 | Lectures 1–3 each have a resource titled as slides and a video URL in the same subsection. Lecture 4 currently has a slide resource only. | Same-container pairing and lecture number are strong. The inventory alone does not establish each lecture's date or terminal file/video type. Follow the bounded wrappers before claiming downloadable PDF/Kaltura. Lecture 2 explicitly labels its video as a **2024 recording**: reused media can legitimately belong to the current lecture. |
| **Orvosi kémia (2026/27/1)**, 12704 — additional sample | Tiles; 13 sections, 98 modules. Lecture tile section 916/context 6285; fragment has 18 logical activities and 14 dated weekly headings, September 10–December 10 | September 10, 17 and 24 each expose a PDF plus Kaltura entry; October 1 exposes a PDF only. Later dated headings currently expose no resources. | Strongest fresh exact-date/container mapping. Same PDF basename appears under four different Moodle file contexts: filenames alone cannot identify/deduplicate resources. Empty future headings are valid current observations, not promises of later material. |
| **Makroszkópos anatómia és fejlődéstan I–II.**, 13030 — additional sample | Topics; 4 sections, 22 modules. Semester area contains “Előadások: LINK” (cmid 19474), plus teaching-aid links; other sections contain references/practice tests | Initial course inventory is a link hub. No terminal lecture-slide/video set was established from the top-level page. | Must resolve the explicit lecture link within a bounded, visible path; arbitrary reference PDFs are not automatically slides. Existing standalone research describes separate lecture course 13326 with folder materials, but this fresh probe did **not** establish that cmid 19474 currently targets it. |
| **Artificial Intelligence Assisted Virtual Care Based on European Health Data Space (ETK2026/27)**, 13666 — bound | Topics; 5 sections, 11 modules. Named themes include Introduction, AI, EHDS and Data Security/Privacy | Eight `resource` modules include presentation-like titles and recordings described as last year's/2025 recordings. | No recognized lecture area or unambiguous teaching date in the inspected metadata. `resource` alone does not distinguish PDF from video; wrappers need resolution. Topic/manual selection is necessary unless further explicit dates are found. |

Biophysics identifiers provide useful reproducible examples: lecture 1 slide/video cmids 32450/32449; lecture 2 33987/35254; lecture 3 37017/38613; lecture 4 slide 39668. The fresh probe did not download these files or resolve every video URL.

Chemistry's three exposed Kaltura entry IDs were identifiable without playback. Its later empty lecture headings and Biophysics' fourth slide-only lecture directly support independent optional results. Hidden/unavailable group folders were observed in Chemistry and were not traversed.

### Metadata reliability

| Metadata | Acquisition / reliability |
| --- | --- |
| Course/section/module IDs, parent section, module type, module ordering | Structured course-state response. Strong identities and containment; order is not a date. |
| Visibility/user visibility | Structured flags where exposed; honor both and access restrictions. Hidden entries are not missing public materials to bypass. |
| Section/topic title, resource title | Structured text, sometimes requiring HTML text normalization. Useful explicit dates/numbers; titles alone do not establish file type. |
| Visible headings, grouped resources, subsection content | HTML parsing; Topics, Tiles and collapsed subsections differ. Tiles content needed a fragment read. |
| File name/type, final resource URL | Terminal links/extensions or bounded wrapper resolution. Generic `mod/resource` requires inspection. |
| Exact dates | Parsed from an owning heading/title or resource evidence. Preserve source and conflicts. Chemistry supplied clear dates; not every course did. |
| Week/lecture number | Parsed title evidence. A lecture number is not necessarily a semester week. |
| Activity dates | Sometimes available, but assignment opening/due dates are not lecture delivery dates. |
| Kaltura identity/location | Stable entry ID plus owning Moodle module/container. Fresh Chemistry evidence supports this. |
| Kaltura creation/publication timestamp or actual player title | Not established by these fresh probes; current discovery does not provide a validated structured creation/publication-date source. Do not use it as a lecture date. |

One concrete adapter hazard: Biophysics HTML area discovery reports a DOM section ordinal of 2, while the structured lecture section ID is 5799. These belong to different identifier schemes. Preserve the scheme/context rather than joining them as if equal.

Historical standalone evidence additionally covers Anatomy PDF/PPT/PPTX/MP3 folder resources and ambiguity between language/program variants on the same date. That evidence demonstrates existing parser paths, not their current live contents.

## 3. FULL-SEMESTER TIMELINE

The fresh registered inventory contained **11 subjects / 18 courses** for 2026/27/1. All sampled Calendar events joined to that inventory by subject identity.

| Calendar range, inclusive | Result | Class events |
| --- | --- | ---: |
| September 7–13 | Complete, past | 15 |
| September 21–27 | Complete, past | 15 |
| September 28–October 4 | Complete, current | 12 |
| December 7–13 | Complete, future | 12 |

Historical occurrences are available through the same existing reader: the first teaching week, three weeks before this research, was returned successfully. Anatomy, Biophysics and Chemistry have dated lecture occurrences in these samples. Anatomy has **two Monday lecture occurrences on the same date**, 12:00–12:45 and 13:00–13:45. Early weeks also contain First Aid/Medical Communication occurrences absent from the later sample, demonstrating that the schedule is not safely reconstructed by repeating one typical week.

This does **not** establish a retention policy, availability of prior academic years, complete treatment of every one-off/cancelled class, or full-semester completeness. No giant semester request was made.

The current RegisteredCourses term adapter exposes labels and GUID identities, not validated teaching-period start/end dates. Public deployed Calendar code contains GET `Calendar/GetExportTermInterval`, plus institutional timetable term/list/read operations. `GetExportTermInterval` is a promising boundary candidate, but its request contract, returned values and applicability to this student's teaching period were not authenticated/validated in this research. Institutional timetable reads are not established as a better source of personal historical occurrences. Keep `GetCalendarEvents` as the actual-occurrence source.

For this faculty's years I–III, the official calendar specifies **September 7–December 11, 2026**. Other years use different/block schedules, so this must not become a university-wide hardcoded range. [Official ÁOK teaching calendar](https://semmelweis.hu/aok/oktatas/tanevbeosztas/).

Recommended bounded strategy:

1. Obtain a confirmed term/training-specific teaching range. Prefer a subsequently validated Neptun boundary read; otherwise store an explicitly confirmed date range, with its provenance. Never infer it from the first/last nonempty Calendar response.
2. Generate all Monday–Sunday selector ranges, including past weeks, intersected with that range. For the cited years I–III range this yields 14 week rows.
3. Retrieve full-day Calendar windows of approximately 28 days, serialized and paced, never exceeding the existing 35-day inclusive limit. Reuse existing session access and error handling. This composition is proposed; only the four seven-day probes above were live tested here.
4. Join by subject/course identities and preserve occurrence identities/times. Deduplicate overlapping boundary reads if used. Respect the reader's already researched containment semantics rather than assuming arbitrary interval overlap.
5. Track loaded/failed ranges explicitly; a failed range is not an empty week. Cache using session generation, training, term and range. Existing short-lived reader caching is not itself a full-semester persistent cache.
6. On authentication failure stop and report it; do not launch new login/session flows. Do not change keepalive behavior in this feature.

`RegisteredCourses.timeTableInformation` remains useful descriptive text, not authority for actual dates, exceptions or holidays. A selected week with no Calendar occurrence can still have valid Moodle materials.

## 4. SELECTOR DECISION

Use the smallest hybrid: **Subject → Week N (date range) → optional lecture occurrence**.

| Choice | Evidence-based assessment |
| --- | --- |
| Week number alone | Too ambiguous: Moodle mixes dated headings, numbered lectures, themes and previous-year media. Week numbering needs a confirmed origin. |
| Lecture date alone | Precise for Chemistry, but excludes undated/topic materials and does not distinguish Anatomy's two same-day lectures. |
| Week/date range with optional occurrence | Supports all semester dates and broad Moodle grouping; concrete date/time selection resolves multiple occurrences without making every interaction complicated. |

Always display the date range. Only show “Week N” when its anchor is confirmed; otherwise use dates alone. Offer “All lectures this week” and date/time choices when there are multiple occurrences. Do not assign the same ambiguous resource silently to both same-day lectures.

Add an explicit **Undated / topic materials** choice, listing visible lecture-related containers/candidates from the bound course. This is needed for the bound Virtual Care course and material outside Calendar coverage. A manual choice records the user association; it does not invent a source date. Resource ordering may help display, not automatic matching.

## 5. MATERIAL MATCHING

The search scope is the selected registered subject's **confirmed Moodle binding**, not fuzzy cross-course title matching. Missing binding is a setup condition, not “no materials.” Course links that lead to a different course need an explicit, visible source decision; do not silently replace the binding or crawl the enrollment list.

Deterministic hierarchy:

1. Load visible course structure and the relevant lecture/topic container. Preserve structured IDs and ancestor relationships.
2. Prefer an explicit teaching date in the owning section/activity heading. Match within the selected range or to the selected occurrence's date.
3. Use strict normalized date evidence in a resource title/filename when its meaning is compatible. Retain contradictions as conflicts. Ignore context-ID digits and entry IDs as dates.
4. Use lecture/week numbers only with an explicit mapping/anchor; numbered lecture 4 is not automatically semester week 4.
5. Associate slide/recording candidates in the same evidenced lecture container. Do not pull the nearest unrelated file from another section simply because dates are absent.
6. Use nearby headings/order only to rank visible candidates for manual selection. Multiple plausible candidates remain ambiguous.

An explicitly attached older recording is not necessarily a mismatch: Biophysics labels a current lecture's recording as 2024. Keep **teaching context date** and **recording/creation year** separate. Do not discard that recording or change its teaching date solely because the years differ.

Slides: existing PDF/PPT/PPTX/PPS/PPSX classification can be reused. PDF was freshly observed; PowerPoint support also has existing code/historical evidence. Other documents such as DOCX may be files but should remain “document” unless lecture context/user choice identifies them as slides. Course descriptions and reference PDFs must not be auto-promoted.

Recordings: reuse Kaltura and supported direct Moodle MP3/M4A/MP4/WAV/WebM paths. A Zoom link is not an acquired recording. The sampled courses also contain `kalvidres` modules; the current wrapper resolver does not implement that module route. Report unsupported candidates explicitly rather than silently declaring no recording. A small separate fixture-backed wrapper adapter may be needed; do not rewrite Kaltura playback resolution.

Each component has its own result: `not_found`, `found`, `ambiguous`, `unresolved`, or `failed`. “Not found” requires a successfully inspected supported scope; unsupported/incomplete traversal is unresolved. Neither/slides-only/recording-only/both are valid. Candidate provenance includes course/section/module identities, stable source identity, title, date evidence, owning container, match reason and whether the user selected it.

Reuse `SLIDES_AMBIGUOUS`, `RECORDING_AMBIGUOUS`, date conflict and acquisition failure codes. Translate missing-resource codes to valid-empty only after successful discovery. Existing “lecture area not found” cannot be treated as proof of empty course content.

## 6. DOWNLOAD AND AUDIO PIPELINE

The acquisition package already resolves a stable Kaltura entry to HLS and invokes FFmpeg. `capture_manifest()` uses an independent Playwright Edge context, defaults to headless, watches matching successful HLS traffic and attempts normal muted playback. It keeps the context alive while the transient manifest is consumed. It does not bridge application cookies. Headless success is possible, not guaranteed for every entry/authentication condition; interactive requirements must remain explicit.

Existing standalone documentation records successful headless Kaltura acquisition. An existing local Biophysics bundle's metadata also records a PDF, Kaltura entry and three MP3 parts. These are historical/local artifact evidence, not a fresh Kaltura playback test today. No large media was needed for this research.

Current audio: first audio stream, MP3, 96 kb/s, mono, 44.1 kHz, no video. Existing segmentation uses **900-second stride plus 5-second overlap** and may merge a very short tail. It produces approximately 15:05 segments, not strictly consecutive 15:00 packages. The bundle path first materializes audio, then encodes its segments; a direct video path may download the full source first.

A local FFmpeg experiment generated 902 seconds of silence and encoded directly into consecutive MP3 files through the segment muxer. Measured durations were **900.009796 seconds** and **1.990204 seconds**, with mono 44.1 kHz audio and a Hungarian filename. No full intermediate recording was created; generated files were removed. This validates local encoding/segmentation, not live HLS transport, cancellation or retry.

For v0.1, retain existing HLS resolution and add a single-pass audio encode/segment output mode: `libmp3lame`, 96k, mono, 44100 Hz, segment time 900, timestamps reset, sequential numbering. Encoding to one known audio format is more predictable than stream-copying potentially different source codecs and timestamp structures. Boundaries remain frame-granular, appropriately “about 15 minutes.” FFmpeg documents the segment muxer and segment-time controls. [FFmpeg format documentation](https://ffmpeg.org/ffmpeg-formats.html#segment_002c-stream_005fsegment_002c-ssegment).

Current lifecycle versus required integration:

| Concern | Current behavior / required small integration |
| --- | --- |
| Dependencies | Host venv lacks Playwright. FFmpeg/ffprobe are installed in a WinGet package but absent from this process's PATH. Edge is installed. Add dependency preflight/configured executable discovery; no installation or PATH modification was performed. Slides must still work without media tools. |
| Timeout | Manifest resolution defaults to 180 seconds; FFmpeg subprocess operations can run up to 7200 seconds, with a network read timeout in the Kaltura path. Keep bounded timeouts, expose progress and allow cancellation. |
| Cancellation/progress | Existing synchronous functions lack end-to-end host cancellation/progress. Run off the UI thread; supervise the child process, terminate/wait/kill on cancellation, close response/browser handles. Use typed numeric progress, not raw stderr. |
| Retry | Existing Kaltura code retries with a fresh manifest once on expiry-style errors. Retain bounded behavior; discard that attempt's staged chunks before retry so timelines are not spliced/duplicated. |
| Partial publication | Reuse private staging and atomic publication. A failed audio attempt must not publish incomplete “ready” chunks or delete already successful slides. |
| Idempotency | Current downloads use collision suffixes; bundles use UUID destinations. Neither is a reusable cache lookup. Add a deterministic identity and verified artifact manifest. |
| Secrets | Keep signed manifest URLs transient; do not persist/log commands, raw stderr, playback URLs or authentication material. Current code already suppresses sensitive FFmpeg output/FFREPORT. |
| Windows paths | Reuse safe Unicode basename handling, reserved-name protection and exclusive publication. Use argument arrays, never shell command interpolation; validate resolved paths stay inside the artifact root. |

For progress, FFmpeg provides machine-readable `-progress`; its output should be translated to safe stage/time values. [FFmpeg documentation](https://ffmpeg.org/ffmpeg.html).

## 7. LOCAL ARTIFACT MODEL

Use a persistent per-user directory such as `%LOCALAPPDATA%\UniversityCopilot\Materials`, following the existing Academic storage convention. The current acquisition default `downloads/bundles` is a standalone working-directory convention, not a host artifact abstraction. Permit later user selection of a root, but do not require it for v0.1.

Proposed small immutable contracts:

| Type | Minimum contents |
| --- | --- |
| `MaterialCandidate` | Candidate ID; Moodle course/section/module identity and identifier scheme; sanitized title/kind; safe canonical navigation reference or stable identity hash; date evidence; container provenance; match status/reason; visibility; supported/unresolved status |
| `MaterialTarget` | Academic subject + term; confirmed binding revision/course ID; selected range; optional occurrence ID/date/time; manual topic association where applicable |
| `LectureBundle` | Target; independently selected slide and recording candidate IDs; optional slide artifact; ordered audio artifacts; per-component stage/status; safe diagnostics; pipeline-policy version |
| `LocalArtifact` | Root-relative path; byte size/hash; media type; source identity; creation time; chunk index/start/end/duration; ready state |

Keep acquisition URLs/session-bearing objects inside the owner. Persist only allowlisted stable identities/navigation references; never store signed HLS URLs, cookies, sesskeys, assertions or raw pages. Source payload dictionaries must not leak into the manifest/UI wholesale.

Derive cache identity from term/subject/target, confirmed binding, selected source identity and pipeline policy. A filename is not an identity. Before reusing a ready artifact, verify it still exists and matches size/hash; distinguish reuse of a local snapshot from fresh source verification. On explicit refresh, re-inspect the source; same module titles can change. Source file validators, when available, improve freshness but were not validated by this research.

Suggested readable names are `<safe-subject>_<date-or-week-range>_<short-identity>_slides.pdf` and corresponding `_audio_001.mp3`, `_audio_002.mp3`. Include a short stable identity to separate multiple same-day lectures, language variants and collisions; cap total path lengths. Use the original slide format. For undated selections use a topic/identity label rather than inventing a date.

Persist successful artifacts across restart. Clean abandoned private staging without deleting published files. Cancel/invalidate queued work on logout/session generation change; never publish a stale result for another account/selection. Scope private cache ownership per account without storing credentials. Existing local artifacts may remain available independently of a live login.

Open/reveal only application-owned, validated local files using `QDesktopServices`/`QUrl.fromLocalFile` or a carefully bounded platform reveal helper, not arbitrary shell strings. UI actions should resolve root-relative manifest paths and check containment/existence first.

## 8. MATERIALS UI V0.1

`companion/window.py` already builds a `QTabWidget` with Keepalive, Plan, Register and Academic. Append Materials as tab five, preserving existing indices/behavior and the Neptun/Moodle/Copilot surface shell. No wider redesign is needed.

Minimal layout:

- Subject dropdown from registered inventory; show confirmed Moodle binding or a clear setup action using the existing binding mechanism.
- Week/date-range selector covering the confirmed full term; optional occurrence selector and Undated/topic choice.
- **Search** for bounded metadata discovery; **Retrieve selected** once unique/manual candidates are known. Separating metadata from media avoids unexpectedly large transfers while browsing targets.
- Independent Slides and Recording cards: found/not found/ambiguous/unresolved/error; candidate title and relevant source/date evidence; candidate chooser when needed.
- Output list: slide Open/Reveal, ordered audio chunks with duration and Open/Reveal; per-component progress, cancel and retry.

Keep implementation diagnostics out of routine flow; offer concise explanations/details when they affect a choice. Do not show raw URLs/errors. Do not add transcription, notes, assignment extraction, exams or registration actions here.

Moodle unauthenticated, missing binding, course-read failure, unsupported acquisition path, Kaltura failure, download/FFmpeg failure and filesystem failure remain distinct. Slides-only is successful; slides ready plus audio failed is a partial acquisition with an audio retry action. Unknown Calendar coverage does not imply no Moodle materials.

## 9. IMPLEMENTATION PLAN

Smallest reliable next patch, in dependency order:

1. Add Materials DTOs and pure candidate/matching logic; reuse date/classification/selection primitives. Define independent optional-result and ambiguity semantics first.
2. Add a Materials service/controller/view boundary, owned by the host, appending the fifth tab. Reuse registered inventory and BindingStore. Do not depend on Academic's selected week/widget state.
3. Add confirmed term-range handling and paced Calendar-window composition. Preserve `CalendarReader`, authentication and keepalive behavior. Expose partial coverage and optional occurrence refinement.
4. Extend the existing Moodle owner's worker operation queue for bounded material inspection. Reuse course state, Tiles fragments, grouping and wrapper resolution. Enforce visibility, redirect/read budgets and generation cancellation; add generic-topic candidates so the currently bound undated course is usable.
5. Add manual disambiguation and explicit linked-course/unsupported-module handling. Resolve approved resource wrappers before asserting terminal media type; add only a narrowly tested `kalvidres` adapter if v0.1 must retrieve those candidates.
6. Add an owner-managed acquisition job using existing file/Kaltura logic, dependency preflight and a consecutive-chunks policy. Prefer direct single-pass segmentation; retain private staging and independently publish successful components. Keep live playback details inside the worker.
7. Add durable artifact manifests/cache lookup and safe Open/Reveal. Complete logout/shutdown/cancel handling before enabling retrieval.

Future focused offline checks should cover: empty/slides-only/recording-only/both; multiple candidates; dated Tiles and collapsed Topics; undated topic course; hidden resources; DOM-ordinal vs database-ID separation; older reused recordings; same-day multiple occurrences; linked course scope; unsupported wrappers; past-week selection and failed Calendar windows; auth-generation cancellation; owner isolation; redirects/partial cleanup; Unicode/collision-safe paths; restart cache validation; audio boundaries and mid-process failure. Then rerun the existing relevant host and imported Moodle checks. No tests were added or changed in this research turn.

Existing all-or-nothing `create_bundle()` and standalone login orchestration should remain intact for their existing callers. The new feature needs a small coordinator over shared primitives, not a duplicate Moodle/Shibboleth/Kaltura protocol implementation.

## 10. OPEN QUESTIONS

These are bounded implementation unknowns, not reasons to guess:

1. **Semester boundaries:** validate `GetExportTermInterval` inputs/output and whether its interval represents teaching dates. Until then, use an explicitly confirmed program-specific range with provenance.
2. **Retention:** current-term past events were verified; older-term retention and every exceptional/cancelled-event case remain unknown.
3. **Linked Anatomy course:** resolve the current lecture-link target read-only before deciding whether the existing binding needs an explicitly approved material-source association.
4. **Generic recording wrappers:** inspect only selected visible `kalvidres`/resource wrappers and add fixtures; the current metadata proves their presence, not successful media acquisition for every one.
5. **Undated Virtual Care mapping:** no deterministic Calendar-date link was established. Manual topic/candidate selection is the honest v0.1 fallback.
6. **Kaltura runtime:** historical success exists, but current host Playwright availability and live headless playback still need validation during implementation. Do not promise silent playback for entries that require independent interaction.
7. **Live direct segmentation:** the local single-pass encoder experiment passed; streaming retry/cancellation still needs a bounded end-to-end acquisition test after the worker adaptation exists.
8. **Freshness/storage:** v0.1 can use explicit refresh, source identity, hashes and persistent local snapshots. Automatic cache eviction and robust remote-version validators are later policy decisions; do not silently redownload large media.

The evidence is sufficient to design the fifth tab now. It does not justify universal automatic date matching: precise date/container matches can be automatic, while topic-only, linked and ambiguous resources need visible user choice.
