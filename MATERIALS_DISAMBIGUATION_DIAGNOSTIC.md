# Materials date/lecture disambiguation diagnostic

Research date: 2026-09-29. **No production code or tests changed.** No bindings, teaching ranges, registration settings or Moodle content changed. No slide/audio/video downloads. Temporary diagnostic instrumentation observed the existing matcher without changing its decisions.

**Primary finding:** Biophysics already exposes usable dates in the terminal slide filenames, and Materials extracts them correctly. However, it discards slides outside the selected date **before** propagating their dates to recordings in the same lecture containers. Those recordings remain undated, so the final component reducer declares ambiguity even though the target recording was successfully matched.

**Separate finding:** Anatomy links to a folder in a different Moodle course. The current wrapper allowlist blocks that folder. A bounded diagnostic inspection confirmed that the folder is accessible and contains short dated recording filenames, but Materials also omits the existing acquisition package's course-year enrichment needed to interpret those dates.

Evidence files:

- [Fresh sanitized search and wrapper traces](debug/materials_disambiguation_trace.json): five searches using the actual `Discovery.search()` implementation; Chemistry, two Biophysics dates, two Anatomy dates; one additional explicitly bounded Anatomy folder inspection.
- [Offline parser and decision probes](debug/materials_disambiguation_offline.json): current functions called on small inputs and sanitized filenames from the fresh reads. These are diagnostic outputs, not new application tests or an implementation.
- [Earlier Neptun Calendar observations](debug/materials_research_live.json): occurrence dates/times used to construct diagnostic targets. Neptun was **not freshly authenticated or re-read** this turn. September 15 Biophysics reproduces the earlier Materials validation date; it was not among that Calendar snapshot's sampled weeks.
- [Earlier live Materials validation](debug/materials_live_validation.json): independently corroborates the September 15 Biophysics result and the semester interval response.

The fresh searches ran in a diagnostic worker through a dedicated instance of the existing `MoodleSessionController`, using its normal authentication and verification flow. No session material crossed into a browser. Each search used three or nine metadata requests, within the existing 36-request/180-second search bounds. The linked-folder investigation read one HTML page, at most 3 MB, without downloading its files. Raw authenticated HTML, authentication bodies and full resource URLs were not saved.

## 1. CURRENT MATCHING PIPELINE

| Stage and actual implementation | Input → output | Metadata transformation / decision |
| --- | --- | --- |
| `companion/materials_view.py:127`, `render()`, `_subject()`, `_week()`, `_occurrence()` | Registered subject, Monday–Sunday range, optional event ID → `MaterialsService.select()` | UI displays event start/end and course code. Default is **All lectures this week**, with no event ID. Selection clears previous Search results. |
| `materials/timeline.py:100`, `SemesterReader.read()`; `companion/calendar_api.py:73`, `NeptunTeachingEvent` | Confirmed teaching range → bounded Calendar windows → sorted, deduplicated events | Calendar preserves subject/course/event/training IDs, local start/end, course code/type and provenance. `occurrences()` filters by exact subject identity, date range and lecture course type. |
| `materials/service.py:263`, `target()` | Selected subject, binding, week and optional Calendar event → immutable `MaterialTarget` | Passes week boundaries, event ID, event **date** and same-day count. Drops occurrence time, course code/ID and training identity from the matching target. It does **not** drop the selected date. With no selected occurrence, `occurrence_date=None` and `same_day_count=0`. |
| `materials/service.py:301`, `_enqueue()` / `_pump()`; `companion/moodle_controller.py`, `read_materials()`; `materials/worker.py`, `run()` | Target and generation ticket → owner-managed worker → `Discovery.search(target)` | Session/selection generation protects against stale responses; no date transformation. Search and acquisition are separate operations. |
| `materials/discovery.py:139`, `Discovery.search()` | Bound Moodle course → course HTML and `core_courseformat_get_state` | Builds section/module maps and parent chains. Requires visibility. If explicit lecture areas exist, narrows to those. Course links and unsupported wrappers are not an automatic cross-course crawl. |
| `moodle_acquisition/parsing.py:143`, `lectures()`; `dates.py:80`, `contextual_evidence()` | HTML activity containers → `Lecture` groups and `Resource` links | Extracts activity/own/ancestor text and resource link evidence. Expanded subsection children belong to their owning group; their independent loop processing is suppressed by `covered`. Tiles fragments go through the same parser. |
| `materials/discovery.py:203` | Structured ancestor names + parsed group evidence → `context` | Every structured ancestor title becomes `lecture_container_text`, without distance/ID. If context resolves to an out-of-week date, the entire group is skipped **before** wrapper reads. This optimization can matter when a parent date is not the child's teaching date. |
| `moodle_acquisition/resolution.py:48`, `ResourceResolver.resolve()` / `targets()` | Resource/URL/folder/subsection wrapper → terminal `Resource` objects | Normal wrapper resolution occurs **before** final `match()`. Redirect destinations, visible links and embedded object/iframe URLs are classified; decoded terminal paths/filenames can add dates. Wrapper evidence is merged. Fetches are constrained by `materials/discovery.py:100`, `_WrapperSession.request()`. |
| `materials/discovery.py:39`, `match()` | Target + context + terminal evidence + lecture-context flag → matched/manual/excluded and date pairs | Resolve date; compare inclusive week and optional exact occurrence date; require manual choice for multiple same-day occurrences; require explicit choice for documents outside verified lecture context. No scoring or fuzzy matching. |
| `materials/discovery.py:244` and `:247` | Match → optional `MaterialCandidate` | **Excluded items are discarded here.** Retained candidates carry only date/type pairs, flattened container display, owning IDs and hashes. Original filename, full evidence provenance and structured ancestor chain are not public candidate fields. |
| `materials/discovery.py:260` | Surviving matched candidates → container-date map → recording enrichment | Only **already matched surviving** lecture candidates seed the map. An undated supported recording in the same container inherits a unique date. Dates from excluded slides cannot contribute. |
| `materials/discovery.py:23`, `component()` | All retained component candidates → result status | `found` requires one matched supported candidate **and exactly one total candidate**. One matched plus two undated/manual candidates is `ambiguous`. Any incomplete-scope diagnostic makes both components unresolved. |
| `companion/materials_view.py:162` | Search result → candidate selectors | Only a `found` component is preselected. Thus the UI leaves the Biophysics recording selector unselected despite a correct candidate with `match_status='matched'`. |

The `Resource` objects and their acquisition URLs remain private to the Moodle owner. `MaterialCandidate` is a sanitized UI contract; retaining raw URLs in it is not necessary to improve matching.

## 2. REAL FAILING EXAMPLES

| Course / diagnostic target | Expected resource based on source evidence | Actual current Search result |
| --- | --- | --- |
| Chemistry, course 12704; September 21–27; September 24, 10:00–10:45, lecture 00 | Label 3181, `2026.09.24.: Redoxireakciók…`; its PDF and `Felvétel` Kaltura link | **Slides found; recording found.** Positive control: the explicit dated-heading path works. |
| Biophysics, course 13092; September 21–27; September 22, 12:00–12:45, lecture 00 | Owning subsection module 37016, lecture 3; resource 37017 PDF filename ends `20260922_jav.pdf`; recording URL module 38613 | **Slides found; recording ambiguous.** Correct recording is matched after same-container inheritance; lecture 1 and 2 recordings remain manual. |
| Biophysics; September 14–20; September 15 date, repeating previous validation | Owning subsection module 33985, lecture 2; resource 33987 `02_Geometriai_optika_20260915.pdf`; URL module 35254, `2. előadás vidója (2024-es felvétel)` | **Slides found; recording ambiguous.** The old recording year is not rejected; its target date is correctly inherited. Other lecture recordings still prevent selection. |
| Anatomy, course 13030; September 7–13; September 7, 12:00–12:45, with another lecture at 13:00 | Link module 19474 → folder module 19771 in course 13326. Plausible first-slot recording: `01_B_260907_1205.mp3`, and corresponding `01_B_ÁOK13-24_Bevezető előadás - DrAltdorfer.pdf`. These are **candidates requiring subgroup/time validation**, not an asserted automatic match. | **Both unresolved**, diagnostics `incomplete_scope`, `unsupported_wrapper`. Search never reaches folder filenames. |
| Anatomy; September 28–October 4; September 28, 12:00 and 13:00 lectures | Folder is accessible, but its freshly observed recording dates end September 21; `07_Medence és csípőízület_Csillag.pdf` has no date | **Both unresolved** from the same wrapper restriction. Even after traversal is repaired, these observations do not establish a September 28 recording or an exact dated slide pairing. |

No wrong automatically selected candidate was observed in these searches. The reproduced failures are conservative ambiguity and incomplete discovery, not evidence of a download failure.

## 3. DATE EVIDENCE INVENTORY

### Chemistry: full observed path

`12704 → Tiles section 916 “Előadások” → label 3181 “2026.09.24.: Redoxireakciók…” → PDF / Kaltura link`

| Layer / sanitized value | Source and current extraction | Survives / consumed? |
| --- | --- | --- |
| Course year 2026/27/1 | Structured course context/title; not a date | Not passed as a filename-year anchor by Materials. Not needed for this heading. |
| Section 916 `Előadások` | Structured name; lecture keyword | Preserved as container display and lecture-context flag; no date. |
| Label/visible heading `2026.09.24` | Structured activity name and parsed Tiles text | Yes: `activity_title`, `lecture_container_text`, `ancestor_container_text`; matcher resolves September 24. |
| PDF link `Redoxireakciók kiemelt szerepe az élő szervezetben I` | Parsed link text; no date | Title preserved. Owning heading supplies date. |
| Terminal filename `orvkem_01_04_altalanos_kemia_roviden_2026.pdf` | Decoded path basename; year only | No calendar date is invented from `2026` or `01_04`. Filename itself is not a candidate field. |
| Recording link `Felvétel` | Parsed Kaltura link in the same dated label | Heading evidence survives and matches. No separate date in inspected stable path. |
| Wrapper / terminal headers / Kaltura entry page | These links were already terminal classifications | No wrapper read needed; no terminal bytes/Content-Disposition or Kaltura metadata API fetched. |

### Biophysics: full observed path

`13092 → section 5799 “Előadások” → owning subsection module → child resource/URL wrapper → PDF filename / Kaltura link`

| Layer / sanitized value | Current extraction | Survives / consumed? |
| --- | --- | --- |
| Owning subsection names `1. előadás…`, `2. előadás: Geometriai optika`, `3. előadás: Hullámoptika`, `4. előadás…` | Group title and structured module name | Number remains text. No structured lecture number or number-to-date map is made. |
| Child resource title `3. előadás diái Fájl` | Parsed resource title | Preserved, but no explicit date. |
| `/mod/resource/view.php?id=37017` | Wrapper resolved before match | ID is navigation identity, not a date. Redirect exposes terminal PDF basename. |
| `03_Hullámoptika_20260922_jav.pdf` | `filename` and `stable_url_path` evidence | September 22 survives and is consumed. Correct slide matches. Similar filenames establish September 8, 15 and 29 for lectures 1, 2 and 4. |
| URL wrapper 38613, `3. előadás videója` | HTML link/page title observed | Link title survives; HTML `<title>` is not separately parsed as date evidence. No direct date here. |
| Lecture 2 wrapper/title `…(2024-es felvétel)` | Recording-year text | Year alone is not a calendar date. It does not block September 15 inheritance. |
| Terminal Kaltura resource | Classified by stable host/path; entry identifier may be held in private metadata | No date in the inspected paths. Search does not fetch Kaltura entry metadata or playback. Entry IDs are not treated as dates. |
| Sibling slide's date → recording | Existing same-container rule | Target container receives the date. **Other containers lose their slide dates before inheritance**, leaving their recordings manual. |

The structured state exposes actual child sections as well as the owning subsection modules. The retained candidate for lecture 3 uses section 5799 plus owning module 37016; the child PDF module 37017 and its child-section ancestry are not represented as separate public fields. The stable source hash still distinguishes resources.

### Anatomy: full observed path and boundary

`13030 → section 4197 “2026/27/1” → URL module 19474 “Előadások: LINK” → folder 19771 → course 13326 “ANA: Előadások / Vorlesungen / Lectures (2026/27)” → files`

The normal search resolves the first redirect, then `_WrapperSession` rejects module 19771 because it is absent from course 13030's allowed module set. The fallback retains the original generic link as unsupported. The separate one-page diagnostic read confirmed course 13326 in the folder navigation, folder title `ÁOK Makro1 előadások`, and **18 terminal file links**.

| Evidence at linked folder | Current Materials behavior | Diagnostic result |
| --- | --- | --- |
| Explicit course year `2026/27` | Unreached; not wired into Materials enrichment anyway | Sufficient year context for existing short-filename parser, without using the current system year. |
| `01_A_260907_0958.mp3`, `01_B_260907_1205.mp3`, `02_B_260907_1301.mp3` | Unreached; ordinary `resource()` also produces no date from these names | Existing `resource_evidence(..., course_years(...))` resolves September 7. `0958/1205/1301` remain untyped filename text, not validated teaching times. |
| `03_B_260914_1159.mp3`, `04_B_260914_1255.mp3` | Same | September 14 resolved with explicit course year. |
| `05_A_260921_0957.mp3`, `05_B_260921_1158.mp3`, `06_A_260921_1056.mp3` | Same | September 21 resolved with explicit course year. Ten audio filenames in total gain dates through existing enrichment. |
| `01_B_ÁOK13-24_Bevezető előadás - DrAltdorfer.pdf` | Title/filename could supply lecture/subgroup association after traversal | No date; `01_B` and group text need a validated association, not nearest-file selection. |
| `05_A könyök és kéz Kocsis 202609.pdf` and `.pptx` | Month-like text, not full date | No day can be established. Neither is automatically equivalent to the selected lecture. |
| `07_Medence és csípőízület_Csillag.pdf` | Numbered undated slide | No September 28 date established by this metadata. |

No file contents, media creation metadata or download headers were needed or read. Their dates remain unknown, rather than assumed absent. The linked folder is a real additional course boundary; this report does not recommend bypassing that boundary with unrestricted crawling.

## 4. PARSER / CANDIDATE / MATCHER AUDIT

### Recognized formats and call sites

`moodle_acquisition/dates.py:9` recognizes validated calendar dates in **YYYY-MM-DD, YYYY.MM.DD, YYYY/MM/DD** with two-digit month/day, and compact **YYYYMMDD** (compact year limited to 19xx/20xx). A trailing dot works. Invalid dates are rejected.

It does not recognize `2026.9.24.`, Hungarian month names (`2026. szeptember 24.`), English month names, day-first dotted dates, month/day without year, lecture labels or week labels as calendar dates. These limitations were reproduced offline; they did **not** cause the successfully parsed Chemistry/Biophysics examples.

`short_filename_evidence()` supports YYMMDD only with an explicit unique compatible year from the course title. **The standalone `MoodleClient.list_lectures()` calls this enrichment at `client.py:94` / `:121`; Materials calls `lectures()` and `ResourceResolver` directly and omits it.** This is a caller integration gap, not a need to invent a new six-digit parser.

Call paths:

- Section names: `Discovery.search():203` → `evidence()`.
- Activity/own/ancestor text: `lectures()` → `contextual_evidence()` → `evidence()`.
- Link title and decoded terminal filename/path: `resource()` → `resource_evidence()`; called again by wrapper resolution.
- Wrapper visible content: `ResourceResolver.targets():118` → `own_text()` → ancestor evidence.
- Query parameters: `stable_url():21` strips all but allowlisted numeric navigation parameters before resource parsing. Query dates are not parsed. Fragment dates are not parsed. No fresh failure here depended on a query date.
- Content-Disposition filenames: not read during Search. HTML `<title>` outside the chosen wrapper content is not independently consumed.

Known Moodle pluginfile context IDs are removed before path date parsing; Kaltura entry identifiers are excluded from the parsed path tail. However, the parser still interprets an eight-digit date-shaped number elsewhere in a path as a date. An offline example in a numeric content-path segment demonstrates that a typed path/filename policy would be safer than broadening date extraction across arbitrary IDs.

### Candidate preservation

| Metadata | Current `MaterialCandidate` contract |
| --- | --- |
| Moodle course, section and owning module IDs | Preserved; section scheme is explicit. |
| Owning container identity | Preserved as `module:N` or `section:N`. |
| Section/ancestor display names | Flattened string; not a structured chain. |
| Subsection/group title | May be absent from `owning_container` because that display uses structured section ancestor names. Group/module ID survives. |
| Actual child module and child-section identity | Not separately preserved when grouped under an owning subsection/label. |
| Resource title / terminal kind | Preserved. |
| Terminal filename | Not a separate field; may happen to equal title, but Biophysics keeps its generic activity title instead. |
| Stable source identity | Hash preserved; raw resource URL stays private. |
| Date evidence | Reduced to `(ISO date, source_type)` in `match():49`. Source token, origin and distance from `DateEvidence` are lost **after the initial date decision**. |
| Lecture number, week number, subgroup, teaching time | No structured fields. |
| Original reference / wrapper chain | Not public; private terminal Resource exists, but a complete structured navigation chain is not retained. |
| Match reason and status | Preserved; conflict reason is a broad message rather than a detailed provenance trace. |

Initial `resolve_date()` sees the full evidence objects before this reduction. Thus the primary Biophysics failure is **not** caused by dates being dropped during candidate serialization. The loss matters for auditability, later semantic decisions and UI explanations.

`resolve_date()` is strict: priority does not automatically pick a winner when local dates conflict. A 2026 teaching heading plus a fully dated 2024 filename yields manual conflict. This is reproduced offline; the actual Biophysics `2024-es felvétel` contains only a year, so it does not trigger that conflict. Distinguishing teaching date from asset/recording date requires semantic provenance, not simply preferring every newer date.

## 5. DECISION TRACES

### Chemistry, September 24

1. Target is September 21–27, exact occurrence date September 24, one same-day lecture.
2. Dated label 3181 yields consistent September 24 context. Other dated labels are skipped by the range gate.
3. PDF and recording link inherit label context. Their own filenames/links add no contradictory complete date.
4. Both match range and exact date; lecture context is verified; same-day guard passes.
5. One candidate per component → `found` → UI preselects both. **No failure.**

### Biophysics, September 22

| Owning module / lecture | Evidence discovered from slide | Slide decision | Recording's initial decision | Recording after inheritance |
| --- | --- | --- | --- | --- |
| 32448 / 1 | `20260908` in terminal filename | Excluded, removed | Manual, no direct date | Remains manual because sibling date was discarded |
| 33985 / 2 | `20260915` | Excluded, removed | Manual; `2024` alone is not a date | Remains manual for the same reason |
| 37016 / 3 | `20260922` | Matched, retained | Manual, no direct date | Matched from surviving sibling/container date |
| 39666 / 4 | `20260929` | Excluded, removed | No recording discovered | No recording candidate |

Final recording list: three candidates, one matched. `component()` explicitly returns `ambiguous`; the UI correctly follows that status. The right candidate was **not overwritten or misdated**. The aggregation includes avoidable alternatives because date propagation occurs too late.

The diagnostic counterfactual uses only already discovered dates: retain the unique date for each narrow owning lecture container before filtering, associate that container's undated recording, then apply the target. Lectures 1 and 2 would be excluded as September 8/15, leaving lecture 3. This is a proposed ordering change, not a production patch or weaker ambiguity rule.

September 15 repeats the same behavior with lecture 2 matched and lectures 1/3 manual. The reused 2024 recording remains a valid source attached to the 2026 teaching container.

### Anatomy, September 7 and September 28

1. Bound course 13030's allowed lecture module is 19474; title has no date.
2. Its URL wrapper redirects to folder 19771.
3. Before that folder can be read, `_WrapperSession.request()` rejects it because its module ID is outside the allowed set.
4. Search catches the read failure as incomplete scope and uses the original generic link. It has no teaching date and is unsupported.
5. Both components become unresolved. The same-day matching decision is never reached for actual files.
6. Separate diagnostic read proves the folder belongs to course 13326 and contains September 7 recordings. The current path's missing evidence is not proof of source absence.
7. Even with discovery/enrichment repaired, the September 7 folder has several A/B recordings, two selected-subject occurrences and undated corresponding slides. Date alone cannot choose all of these correctly. The `1205`/`1301` values resemble recording start times but their meaning is not validated; do not silently equate them to teaching start times.
8. September 28 has no matching dated recording in the inspected folder. Fixing traversal cannot create missing source metadata.

## 6. ROOT CAUSES

| Finding | Classification from brief | Evidence and consequence |
| --- | --- | --- |
| Biophysics false recording ambiguity | **E — matcher uses evidence incorrectly** | Dates are correctly extracted, but target filtering discards sibling anchors before container association. Final exact-one-total rule then exposes ambiguity. |
| Anatomy linked folder unreachable from bound course | **I — explicit scope/ownership limitation** | Module 19474 redirects to 19771 in different course 13326; current allowlist rejects the latter. Not an authentication failure in the diagnostic read. |
| Anatomy short filenames not enriched | **B — existing parser capability not invoked by caller** | Actual `260907`/`260914`/`260921` filenames yield no default date; existing course-year enrichment resolves them. Blocked traversal is the first failure; enrichment is the next independent gap. |
| Anatomy same-day/subgroup alternatives | **H — legitimate alternatives need a validated association or manual choice** | A/B recordings and two event times; date alone insufficient. File time semantics and subgroup-to-Neptun mapping remain unverified. |
| September 28 Anatomy recording | **A — date metadata absent in inspected source** | No dated September 28 recording among the 18 links. This is bounded to the inspected folder, not a university-wide absence claim. |
| Candidate loses full provenance and child identity | **C — model reduction** | Exact reduction sites above; not the primary reproduced Biophysics cause. |
| Full old asset date conflicts with current teaching date | **E, semantic limitation; offline only** | All local date evidence is treated as competing calendar dates. Not the observed `2024` year-only case. |
| Hungarian month names/single-digit dates | **B, parser limitation; offline only** | Unsupported formats; no fresh sampled failure attributed to these. |
| Same-day occurrence time/course omitted | **F, target contract limitation; source inspection** | Exact date passes correctly; time/course do not. Explicit same-day target remains manual; no-occurrence mode sets count zero. |

**G (matching ordinary wrappers before terminal metadata) is not the primary cause:** Biophysics wrappers are resolved before matching and their filenames are used. Anatomy fails traversal, while the earlier out-of-week context shortcut is a separate potential pre-resolution loss. **D is not demonstrated as the primary failure:** the initial matcher consumes the date evidence it receives.

## 7. COURSE-STRUCTURE FINDINGS

**Explicit dated labels:** Chemistry's Tiles fragment preserves heading ownership and works without using an upload year or filename date. Preserve this behavior.

**Numbered subsections:** Biophysics is not actually date-free: its slide terminal filenames provide anchors after resolution. Number 3 alone is not enough, but the independently dated sibling identifies that narrow container. `match(number_dates=..., title=...)` has an optional explicit mapping branch; no Materials caller supplies either parameter. The teaching-range `numbered` checkbox changes week labels only. There is no learned lecture-number mapping in Search.

**Linked shared folder:** Anatomy separates the enrolled course from the lecture repository. Folder files mix lecture number, A/B grouping, recording date/time-like tokens and undated slides. A whole folder must not become one teaching-date container; `dates.annotate()` already avoids blanket inheritance for folders. Access to a linked course does not establish its cohort/lecture mapping by itself.

**Two same-day lectures:** Calendar and the UI preserve times and course code, but `MaterialTarget` does not. With an explicit occurrence and `same_day_count=2`, even a matching date is manual. In default all-week mode the count is zero and date matching can succeed; that can represent week-level materials but must not be described as an exact occurrence pairing. No valid automatic distinction between the two Anatomy slots was established.

## 8. RECOMMENDED MATCHING ARCHITECTURE

Use **collect context → resolve bounded wrappers → enrich evidence → establish narrow container associations → filter by selected target → select per component**.

1. Retain structured course/section/subsection/owning-module/child-module provenance privately. Keep safe display fields for the UI. Do not move acquisition URLs or credentials into UI models.
2. Resolve relevant wrappers before final date decisions. Keep bounds, visibility checks and origin validation. Any early date shortcut should use an established teaching date for that exact container, not a flattened ancestor or an asset date.
3. Call the existing course-year filename enrichment using the actual source course's explicit academic year. Preserve full date evidence provenance through decisions. Keep teaching, upload, creation and recording dates semantically distinct; unknown filename semantics remain explicit.
4. Establish a unique, nonconflicting teaching anchor for each narrow lecture container using all resolved sibling evidence, **including dates outside the target week**. Do not propagate across an entire folder or broad lecture section.
5. Associate eligible undated sibling recordings, then apply the target's range/date. Retain real conflicts and multiple legitimate alternatives. Do not simply modify `component()` to ignore every undated candidate.
6. Represent linked repositories as an explicitly validated source edge from enrolled course to destination course/folder, preserving both identities and visibility. Keep unknown cross-course destinations unresolved pending a scoped source decision; do not globally relax the wrapper allowlist.
7. Carry event time/course identity where exact occurrence matching is claimed. Use them only when Moodle has a validated corresponding time/group convention. Otherwise present the remaining manual choice and optionally retain an explicitly confirmed association scoped to subject/source/term/occurrence.
8. Show why each retained candidate is matched/manual/conflicting. Preserve separate slide and recording outcomes.

No LLM matching, fuzzy title matching, confidence scores or implicit lecture-N = week-N assumption is needed.

## 9. SEMESTER RANGE DIAGNOSTIC

Manual input is **intentional current implementation**, not a failed response parser or an unwired successful API result:

- No production Python caller of `GetExportTermInterval` exists. `MaterialsService.choose_term():164` loads only `RangeStore`; without a saved range, the UI opens the confirmation dialog.
- `SemesterRange` accepts only `user_confirmed_teaching_period` provenance. `confirm_range()` saves it by term/training and loads Calendar. The wiring for confirmed manual ranges works.
- The earlier authenticated diagnostic did call `Calendar/GetExportTermInterval`: HTTP 200, September 1, 2026 through January 31, 2027. Those broad dates were rejected **as teaching-period boundaries**, not as an invalid response shape. The saved result is in `materials_live_validation.json`.
- Existing `RegisteredCourses/GetTerms` adaptation returns label/identity pairs only. No inspected existing endpoint contract establishes faculty/year-specific first and last teaching days. Calendar's first/last nonempty event is not a validated substitute.

Smallest likely improvement, depending on the intended semantics: use a validated, correctly scoped export interval as a **browsing range** with explicit provenance and no automatic Week 1 claim; retain a distinct confirmed teaching origin for semester-week numbering. If exact teaching boundaries are required automatically, first establish a term/training/cohort-specific source. Do not silently label September 1–January 31 a teaching period. No semester fix was implemented or fresh interval read attempted in this diagnostic.

## 10. IMPLEMENTATION PLAN

Proposed only, in order:

1. Fix the Biophysics ordering: build narrow-container date associations before target exclusion. Add future fixtures reproducing one matched plus two unnecessarily undated recordings, including the 2024 reused recording. Preserve genuine ambiguity.
2. Retain structured safe provenance and integrate the existing explicit-course-year enrichment. Future cases should cover eight/six-digit filenames, conflicting meanings, known numeric IDs, month-only strings and source academic-year mismatches.
3. Implement a bounded, validated linked-source adapter for Anatomy-like folders, preserving enrolled-course and material-source identities. Do not alter authentication/session ownership or permit arbitrary cross-course traversal.
4. Add explicit occurrence context and scoped manual association for genuine same-day/subgroup alternatives. Validate the A/B and filename-time conventions before automating those choices. Do not infer them from recording order.
5. Re-run the three course structures with metadata-only reads, then only the relevant fixture suites after an implementation is authorized. Treat term-boundary work as a separate small change once its semantic contract is agreed.

No production fix or test changes were made during this task.

## 11. OPEN QUESTIONS

- Is Anatomy A/B a stable cohort convention, and does `ÁOK13-24` reliably identify this student's lecture stream for each term? The labels suggest an association; this diagnostic does not establish that contract.
- Are filename time tokens recording start times, teaching start times or another clock? September 7's 12:05/13:01 values do not exactly equal Calendar start times.
- Which explicit association should be retained when two lectures share a date and some slides have only a lecture number? A user's scoped confirmation is currently the reliable fallback.
- Can a linked shared repository expose its visibility and current academic-year scope through an existing read contract suitable for production validation? One accessible folder is not proof of all destinations being suitable.
- Does an additional source contain a September 28 Anatomy recording, or had it not yet been published? None was present in the inspected folder.
- A genuine date-free numbered course still needs an explicit number/date anchor. The sampled Biophysics course does not need guessing because resolved slide filenames already provide dates.
- Kaltura entry metadata and terminal download-header names were not fetched. Neither is needed to explain the reproduced Biophysics failure; any future use must distinguish media creation date from teaching context.

The observed central failure can be repaired by preserving and associating evidence earlier. It does not call for weaker matching or automatic selection among genuine alternatives.
