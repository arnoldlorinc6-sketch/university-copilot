# Moodle assignment/deadline extraction research

Research date: 2026-09-26. Deployment: Semmelweis Moodle at `https://itc.semmelweis.hu/moodle/`.

**Recommendation:** use `core_courseformat_get_state` as the assignment inventory; enrich it with explicitly typed `assign` / `due` calendar events; obtain missing dates, especially opening dates, from module-scoped `data-region="activity-dates"` fragments. Neither course state nor the timeline provides all the required information alone.

This is a research report, not an implemented extractor. No production behavior, authentication architecture, Neptun functionality, or application settings were changed. Temporary probes used the existing Moodle authentication implementations in isolated contexts and were removed after use. Requests and WebEngine authentication remained independent. No authentication material, authenticated HTML dumps, signed URLs, submissions, or grades were retained. No business-write endpoint was invoked; normal page reads can still cause Moodle's ordinary access logging.

Evidence labels below mean:

- **Live response:** a successful authenticated read of this deployment, reduced to selected fields/structural summaries.
- **Browser observation:** a request name observed during ordinary page navigation, without capturing its body or response. This proves invocation, not response correctness.
- **Code/fixture:** inspected local implementation or synthetic fixture; not evidence that this deployment exposes a service.
- **Upstream:** official Moodle documentation/source; deployment support remains unproven unless separately tested.

## 1. CURRENT CODE FINDINGS

| File | Finding and reuse boundary |
| --- | --- |
| `companion/moodle_controller.py` | `MoodleSessionController` owns a private Moodle client. `_MoodleLoginWorker` authenticates and verifies access with `list_courses()` off the UI thread. Generation/cancellation handling disposes stale clients; public signals expose sanitized immutable authentication state. There is no general assignment-read worker API yet. |
| `companion/moodle_connect.py` | Supplies credentials to the existing authentication workflow. Extraction should use the controller's authenticated client, rather than create another login or expose its session to the UI. |
| `companion/moodle_browser_login.py` | Independent browser authentication coordinator. Browser authentication is not a source of Requests cookies or tokens. No browser integration changes are needed for extraction. |
| `moodle_acquisition/auth.py` | Existing Shibboleth/SAML flow and request helper with timeout and sanitized transport errors. Reuse it; do not reproduce authentication. |
| `moodle_acquisition/client.py` | `html()`, `list_courses()`, `tile_fragment()`, and the client's session are useful building blocks. `tile_fragment()` already calls `core_get_fragment` with the authenticated session and privately obtained page sesskey. Returned JavaScript is not needed for extraction. |
| `moodle_acquisition/parsing.py` | Course-link discovery, stable URL filtering, structural activity identifiers, Tiles section/context association. However, `areas()` selects lecture-like headings and `lectures()` groups resource ownership; these are not complete assignment enumeration APIs. |
| `moodle_acquisition/resolution.py` | Bounded wrapper traversal and stricter origin/path checks provide useful patterns. Do not run assignment discovery through the lecture-resource ownership rules, which can suppress child records. |
| `moodle_acquisition/dates.py` | Infers lecture dates from titles, filenames, and context. It deliberately removes `.activity-dates` in `own_text()`. Its date-only evidence must not be reused as assignment opening/deadline evidence. |

Origin-check detail: `MoodleClient.html()` checks the initial URL's network location, rather than enforcing the complete HTTPS origin, Moodle path, and redirect chain. The new reader should enforce those boundaries narrowly, following the resolver's approach, without refactoring unrelated acquisition behavior. A canonical assignment URL needs only the validated Moodle base and numeric cmid.

Existing fixtures cover Tiles fragment requests, ambiguous section/context metadata, subsection resource ownership, expiration, and error redaction (`moodle_acquisition_tests/test_engine.py`, `test_resolution.py`, `test_bundle.py`). The Biophysics fixture concerns lecture-date inheritance. They do not currently establish assignment-calendar joins or assignment deadline semantics.

## 2. LIVE / FIXTURE EVIDENCE

### Representative course sample

The existing discovery method returned twelve course links. Five course pages were inspected; three provided the representative assignment evidence below. This is a bounded account-specific sample, not a complete catalogue audit.

| Course | Live format / structure | Structured assignments | Important observation |
| --- | --- | --- | --- |
| Mesterséges intelligencia, mint tanulási segédeszköz, course 12828 | `format-topics`; 10 state sections, 30 modules; subsection wrappers also present | 5 | All five cards had explicit opening and due labels. Completion states 0 and 1 were present. |
| Orvosi kémia, course 12704 | `format-tiles`; 13 state sections, 98 modules | 2 | Initial HTML had no assignment cards or links. State nevertheless exposed both assignments. A targeted Tiles fragment exposed one of them. |
| Orvosi biofizika I., course 13092 | `format-topics`; 13 state sections, 59 modules; nine subsection elements in the page | 5 | Hungarian date labels; two assignments were structurally present but unavailable to this user. No completion-state field was returned for these assignment modules. |
| Makroszkópos anatómia és fejlődéstan I–II., course 13030 | `format-topics`; 4 state sections, 22 modules | 0 | No assignments in this particular course's returned state. Linked Anatomy courses were not recursively audited. |
| Orvosi kommunikáció, course 12723 | `format-topics`; 10 state sections, 49 modules | 0 | Negative sample; no assignments in returned state. |

### Structured course state

**Live response:** POST to Moodle's `lib/ajax/service.php`, method `core_courseformat_get_state`, arguments `{"courseid":12828}`. The normal session/sesskey mechanism is required internally; authentication query values are deliberately omitted here.

The AJAX envelope's `data` was a **JSON-encoded string**, not already an object. After decoding, it contained `course`, `section`, and `cm`. This behavior was observed for Topics, Tiles, and the subsection-heavy samples.

Sanitized subset of a real decoded module:

```json
{
  "id": "22715",
  "module": "assign",
  "modname": "Assignment",
  "name": "A 3. heti feladat feltöltése",
  "sectionid": "<numeric section id>",
  "visible": true,
  "uservisible": true,
  "completionstate": 0,
  "url": "/moodle/mod/assign/view.php?id=22715"
}
```

The example URL was reduced to its canonical path. Other state fields included `sectionnumber`, `hascmrestrictions`, `accessvisible`, `istrackeduser`, and sometimes `isoverallcomplete`. Sections exposed `cmlist`, `component`, `itemid`, and `parentsectionid` fields for representing structure.

Use **`module == "assign"`** as the type discriminator. `modname` was **`Assignment`** in one course and **`Feladat`** in Biophysics: it is localized display text here. `cm.id` was a numeric string representing the course-module ID.

**No opening date, due date, cutoff date, or activity-date HTML was present in the inspected assignment state objects.** State provides identity, structure, visibility, and some completion metadata; it does not solve deadline extraction.

### Calendar and assignment-service probes

| Method | Evidence on this deployment | Consequence |
| --- | --- | --- |
| `core_calendar_get_action_events_by_course` | Successful live responses using `courseid`, `timesortfrom: 0`, `limitnum: 50`. AI returned six events; Biophysics returned none. | Useful enrichment, but not a complete inventory or deadline source. |
| `core_calendar_get_calendar_upcoming_view` | Successful live responses with `courseid`; returned `events` and calendar context metadata. Tested AI, Biophysics, and Chemistry. | Includes due events absent from the action feed, but the upcoming window still omits other events. |
| `core_calendar_get_action_events_by_timesort` | Observed as an actual dashboard browser request. Its response was not captured in the browser probe. | Confirms the timeline's method name; does not prove exhaustive task coverage. |
| `core_get_fragment` | Successful live response for `component: format_tiles`, `callback: get_cm_list`, course context 6285, section ID 917. | Provides scoped Tiles activity HTML when needed. |
| `mod_assign_get_assignments` | Browser-session AJAX probe returned `servicenotavailable`. | Not currently usable through this tested transport. This does not establish whether a separately provisioned mobile/token service exists. |
| `core_course_get_contents` | Same `servicenotavailable` result. | Do not build v0.1 around assumed mobile-service availability. |
| `core_course_get_course_module` | Same `servicenotavailable` result. | Course state is the observed usable structured alternative. |

Other candidates such as `mod_assign_get_submission_status`, batch action-events by courses, and a general historical calendar API were not validated. No token provisioning or alternate authentication route was attempted. Upstream AJAX documentation distinguishes browser-callable functions from merely existing web-service functions. [Moodle AJAX guide](https://moodledev.io/docs/5.0/guides/javascript/ajax).

Sanitized real event subset:

```json
{
  "id": 12347,
  "modulename": "assign",
  "instance": 22715,
  "eventtype": "due",
  "timestart": 1791151140,
  "timeduration": 0,
  "timesort": 1791151140,
  "url": "/moodle/mod/assign/view.php?id=22715"
}
```

Actual responses also contained a nested `course` object with `id`/`fullname`; some contained `action` with a canonical assignment URL and `actionable`. Descriptions, user identifiers, edit/delete URLs, and raw bodies were excluded from retained examples. Do not retain whole calendar events as provenance.

The sampled event `instance` happened to equal the cmid. Do not generalize that equality to all services or versions. Join using the validated assignment URL's numeric `id`, check the course association, and cross-check the module graph. Event ID, course ID, cmid, and assignment database instance ID are distinct concepts.

### Confirmed semantic traps and coverage differences

For assignment **22715**, the action feed returned both:

| Event meaning | Timestamp | Europe/Budapest interpretation |
| --- | --- | --- |
| `expectcompletionon` | 1789984800 | 2026-09-21 12:00 +02:00 |
| `due` | 1791151140 | 2026-10-04 23:59 +02:00 |

The assignment card and assignment page explicitly showed the latter as **Due**. The earlier completion-target event was already flagged overdue, while the due event was not. Using the first event, minimum timestamp, or any generic `overdue` flag would produce a false deadline/overdue result.

For the same course:

- State identified five assignments. Two had completion state 1.
- The action feed returned only the other three assignments, each with a completion-target event and a due event.
- The upcoming-calendar response included October 4 due events for all four relevant assignments, including the two omitted by the action feed.
- The November 1 due event for assignment 33194 was returned by the action feed but absent from that upcoming response. Its October 5 completion-target event was present there. Therefore, an upcoming result is also a bounded view, not evidence that a missing deadline does not exist.

For Biophysics:

- The action feed was empty.
- The upcoming calendar contained two assignment `due` events and two separate `attendance` events. Attendance entries are outside assignment extraction scope.
- Two other assignment modules had `visible: true` but **`uservisible: false`**. Their course cards displayed dates but lacked clickable assignment links. Their detail pages were not requested. URL presence in state is not permission to traverse them.
- These observations establish omissions; they do not establish the exact server-side reason for every omission.

### HTML fallback and course-format differences

**Topics / subsection-heavy course cards:** scope to an identified assignment, for example `li.activity.modtype_assign`, then read only its own `[data-region="activity-dates"]` children. The sampled cards used `id="module-<cmid>"`; `data-cmid` and `data-modtype` were not universally present. Recover the ID from a validated assignment link or structural module ID, never from title words. Ensure nested child dates belong to that cmid rather than a wrapper or sibling.

**Tiles:** initial course HTML was incomplete for activity discovery. The successful fragment request used the database **section ID**, not the tile's display number:

```json
{
  "component": "format_tiles",
  "callback": "get_cm_list",
  "contextid": 6285,
  "args": [{"name": "sectionid", "value": "917"}]
}
```

It returned `html` and `javascript`. The identified assignment node was `li#module-3198.activity.modtype_assign` with `data-cmid="3198"` and `data-modtype="assign"`. No activity-date block appeared for that assignment in the fragment or its accessible detail page. This establishes **no exposed dates in those inspected fragments**, not a proof about hidden database configuration. State also identified assignment 22214, whose detail page was not sampled.

**Assignment detail page:** `/mod/assign/view.php?id=22715` contained the same semantic activity-date block as its course card. Use this as a targeted fallback after checking current user visibility and validating page/module identity. It avoids dependence on the course's layout, although a dateless assignment remains dateless in this view too.

Observed labels and values included:

- English `Opened:` / `Opens:` / `Due:`. One card opened September 2 at 00:00 and was due October 4 at 23:59; another opened October 5 at 00:00 and was due November 1 at 23:59.
- Hungarian `Nyitva:` / `Esedékes:`. Biophysics cards included September 14 at 00:00 and October 10 at 00:00 respectively.
- Sampled blocks contained localized text, **no `<time datetime>` elements and no numeric timestamp attributes**.

The semantic selector survives the inspected Topics card/detail contexts. Tiles can require a fragment or detail-page read first; the inspected Tiles assignment had no dates, so dated Tiles fallback coverage is not yet demonstrated. Missing opening labels must leave `opens_at` null. Missing date blocks require an explicit missing/unknown provenance reason rather than invented dates.

### Actual browser request observations

A temporary, independent, off-the-record WebEngine context used the existing browser login coordinator. No Requests authentication was injected. It then navigated directly to five ordinary pages without clicking task controls, expanding tiles, submitting assignments, or toggling completion. Each page had a bounded observation window.

| Navigation | Observed task-relevant AJAX |
| --- | --- |
| Topics course | `core_courseformat_get_state` |
| Tiles course | `core_courseformat_get_state` |
| Assignment page | `core_courseformat_get_state`; no assignment-specific deadline AJAX observed |
| Upcoming calendar | No calendar AJAX observed during initial navigation; the initial document GET remains a possible server-rendered source |
| Dashboard / timeline | `core_calendar_get_action_events_by_timesort`; also attempted `core_get_user_dates` |

The read-only observer blocked non-allowlisted AJAX, including Tiles' attempted `format_tiles_set_session_width`. It also blocked ancillary language/recent-item/date-formatting calls (`media_videojs_get_language`, `block_recentlyaccesseditems_get_recent_items`, `core_get_user_dates`) rather than assume they were safe from their names. This limits conclusions about complete UI rendering and subsequent calls. No claim is made about requests triggered by calendar controls or tile expansion, which were not automated.

Separately, the deployment's readable `calendar/amd/src/repository.js` referenced `core_calendar_get_calendar_upcoming_view`, `core_calendar_get_calendar_monthly_view`, `core_calendar_get_calendar_day_view`, `core_calendar_get_calendar_event_by_id`, and `core_group_get_course_groups`. That is deployed-client source evidence, not proof that every method was invoked or successfully callable. Upcoming-view support was independently confirmed by the live read above.

### Datetime evidence

Calendar `timestart` and `timesort` were Unix seconds. They carry an instant independently of how Moodle formats a label. The October 4 due epoch converted to `2026-10-04T23:59:00+02:00`; the November 1 due epoch converted to `2026-11-01T23:59:00+01:00`. Both agreed with the respective server-returned activity labels, including the DST offset change.

The labels were already present in Requests HTML, so JavaScript/browser-local rendering is not required to obtain them. Their observed wall times match Budapest. This does **not** prove the configured server or account timezone identifier; no explicit timezone identifier was established in the sampled configuration. A future parser must verify/record the effective display timezone rather than silently assume every Moodle account uses Budapest.

Normalize Unix instants directly to Europe/Budapest. For localized HTML, parse an explicit recognized language/format, attach a verified source timezone, then convert. Reject ambiguous/nonexistent DST wall times unless the source supplies enough information to resolve them. Do not substitute browser/system local time or a fixed UTC+02 offset.

Environment finding: this Windows virtual environment currently lacks `tzdata`, and `ZoneInfo('Europe/Budapest')` raises `ZoneInfoNotFoundError`. Qt's `QTimeZone('Europe/Budapest')` is available and was used for the research cross-check. A future pure-Python backend implementation needs an explicit timezone-data dependency or a tested existing timezone provider; no dependency was installed here.

## 3. SOURCE HIERARCHY

1. **Inventory and identity: structured course graph.** Decode and validate `core_courseformat_get_state`; collect every `module == "assign"` independently of title, completion, deadline, or layout. Deduplicate by Moodle origin, course ID, and cmid. Preserve access/completion metadata and graph ancestry. Do not filter to lecture sections.
2. **Deadline enrichment: regular upcoming calendar, complemented by action events.** Accept a deadline candidate only from a joined event with `modulename == "assign"` and `eventtype == "due"`. The observed due events used `timestart` and zero duration. For an unfamiliar event shape or nonzero duration, require validation rather than guessing deadline semantics. Use both feeds as bounded enrichment; never delete an inventory assignment because an event is absent. For a future action-feed implementation, validate pagination with `aftereventid`/limits before claiming completeness.
3. **Missing/opening dates: existing scoped module HTML, then targeted accessible assignment pages.** Reuse the course HTML already fetched. If necessary, use a relevant Tiles fragment with verified context/section metadata, or the canonical assignment page. Parse only the identified activity's semantic date block. Do not crawl all wrappers/media or scrape whole-page prose.
4. **Assignment-specific structured services: reserve for later evidence.** The tested assignment service is unavailable through the current browser-session AJAX transport. It is not a production dependency or an automatic alternate-auth fallback.

Keep field-level provenance and conflicts. Two sources with different explicit due values should trigger an unresolved conflict/targeted detail check, not a silent earliest/latest-date choice. A user/group override could explain a disagreement, but override resolution was not verified here.

This hierarchy minimizes localized HTML parsing while accounting for confirmed calendar omissions. The separation between calendar event sorting, event types, and action eligibility also agrees with upstream Moodle's documented calendar design. [Moodle Calendar API](https://moodledev.io/docs/5.0/apis/core/calendar).

## 4. FIELD-BY-FIELD MAPPING

| Target field | Preferred source | Fallback | Confidence and caveats / live evidence |
| --- | --- | --- | --- |
| `course_id` | Validated requested course ID, cross-checked with decoded `course.id` | Canonical course URL; joined calendar `course.id` | High; observed. Normalize numeric strings and reject mismatches. |
| `course_name` | Existing course discovery plus the course heading when needed | Joined calendar `course.fullname` | High for inspected course identity; discovery link labels can be abbreviated. State's sampled course object did not provide a name field. Calendar field structure was observed. |
| `cmid` | Assignment `cm.id` | `data-cmid`, `id="module-N"`, validated assignment URL `id` | High; observed across formats. Do not substitute event ID or assume all `instance` fields mean cmid. |
| `module_type` | `cm.module == "assign"` | `data-modtype="assign"`, `modtype_assign`, corroborated canonical assignment URL | High; observed. `modname` is localized in the state response. |
| `title` | `cm.name` | Identified activity link/heading | High; observed. Plain-text normalize safely; avoid event-name suffixes and navigation text. No keyword classification. |
| `url` | Graph URL reduced to validated HTTPS Moodle assignment path plus cmid | Construct from trusted base and verified cmid | High; observed. Exclude extra parameters, fragments, external destinations, edit/action URLs. |
| `completion_state` | `cm.completionstate` when supplied | Structurally bound completion control only after its value semantics are fixture-tested; otherwise null | High for observed 0/1; absent in sampled Biophysics/Chemistry modules. Absent is not incomplete. No fallback-value interpretation validated live. |
| `opens_at` | Identified activity-date block's explicit opening label | Accessible assignment detail page's corresponding block | Medium; English/Hungarian text observed. No usable structured opening timestamp found. Requires verified display timezone; absent remains null. |
| `due_at` | Joined, explicitly typed `assign` / `due` calendar `timestart` | Explicit Due/Esedékes in the module's semantic date block | High for matching observed calendar/HTML pairs; medium for text-only fallback. Calendar absence, conflicts, overrides, and timezone uncertainty must remain explicit. |
| `source/provenance` | Locally generated field-level evidence | None | Record method or selector, normalized course/cmid/event ID, semantic event/label type, language/timezone basis, retrieval time and resolution status. Do not retain entire event objects, HTML, response headers, or authentication values. Proposed metadata, not implemented. |

Other useful observed fields: visibility/access restrictions, `istrackeduser`, conditional `isoverallcomplete`, event `eventtype`, `overdue`, `timeduration`, and action eligibility. They are distinct from deadline/completion. In particular, `timeusermidnight` is not a due time, and `timesort` must not be used as a generic deadline merely because it equalled due time in some samples. No direct `allowsubmissionsfromdate`, `duedate`, or `cutoffdate` assignment-service fields were successfully retrieved.

Calendar `mindaytimestamp`/`maxdaytimestamp`, observed on some events, must not be promoted to opening/cutoff dates: upstream describes them as limits used when moving calendar events. [Moodle calendar event exporter](https://raw.githubusercontent.com/moodle/moodle/MOODLE_500_STABLE/calendar/classes/external/calendar_event_exporter.php). This is upstream semantic context, not a verified deployment version match.

## 5. FAILURE / AMBIGUITY CASES

| Case | Required handling |
| --- | --- |
| Assignment has no exposed dates | Preserve its identity with null timing fields and an explicit missing-evidence reason. An `assign` module can be used for a grade entry; type alone does not prove a pending dated submission. Do not infer meaning from its title. |
| Completion target and due event coexist | Keep `expectcompletionon` separate; only explicit due evidence populates `due_at`. |
| Multiple due events / overrides | Join by course/cmid; deduplicate identical evidence. Different due instants stay conflicting until a user-specific source is validated. |
| Assignment completed or not actionable | Do not drop its identity/deadline because it disappears from the action feed. Completion does not guarantee a particular submission or grading status. |
| Upcoming horizon / pagination | Missing events are unknown, not absent deadlines. AI's November due date and Biophysics' empty action feed demonstrate this. |
| State-visible but user-unavailable | Preserve known identity/restriction status; do not fetch restricted detail pages or treat graph URLs as access grants. Dates already rendered on an authorized course page may be retained with that provenance. |
| Hidden activity omitted by server | Do not infer its existence or try to discover it by guessing IDs. Report the authorized returned scope only. |
| Titles misleading / generic calendar entries | Require module identity/type. Attendance, quiz, forum, workshop, and general course events are outside v0.1. |
| Tiles lazy content | Use structured inventory first. Verify context and database section IDs before requesting a fragment; do not equate section number with section ID. |
| Subsection wrappers / duplicate links | Treat each cmid as an independent assignment; do not inherit a wrapper's date or suppress children using lecture-resource grouping. |
| Missing completion metadata | Null/unknown; no automatic mapping to incomplete. |
| Localization / timezone mismatch | Explicit parser support and timezone evidence; preserve unresolved values rather than guess. Include DST, midnight and 12 AM/PM cases. |
| Session expires or read fails | Stop the read and expose a sanitized partial/authentication-required result. Do not return a misleading successful empty task list or alter Neptun state. |
| Malformed/changed API shape | Validate envelope, JSON-string/object form, IDs, and types; report unsupported shape. No raw response logging. |
| Calendar/HTML dates disagree | Retain a conflict and resolve with a targeted authorized source; do not silently select the earliest date. |

## 6. PROPOSED V0.1

Implement **assignment inventory and explicit opening/due evidence only**, for selected discovered courses in the current Moodle backend session. Return the requested `MoodleAssignment` fields with nulls, per-field provenance, and separate coverage/conflict diagnostics.

Do not promise that every assignment is unfinished or requires an upload. Include undated assignment records with their state rather than invent deadlines. Keep user-unavailable modules distinguishable from actionable ones. Task inventory should not depend on whether a due date is in the current calendar window.

Use the verified graph and calendar methods, then bounded targeted HTML reads for unresolved fields. No LLM classification, broad full-page text scraping, title/date inference, submission-status guessing, course mapping, task creation, or quiz/forum/workshop expansion. A minimal read-only backend result is sufficient; a new conversational or calendar UI is outside this patch.

## 7. IMPLEMENTATION PLAN

After this report is reviewed:

1. Add a small assignment reader/parser module (for example `moodle_acquisition/assignments.py`) and the assignment result model. Keep it separate from lecture acquisition and `dates.py` heuristics.
2. Add a narrow authenticated read helper or narrowly scoped client methods for course state and the two validated calendar methods. Reuse existing request timeout/authentication handling and Tiles transport. Keep sesskeys and raw HTML inside the backend. Validate exact HTTPS origin, path, redirects, method allowlist, envelope, and response shape.
3. Build the structural assignment inventory, access flags, and canonical URLs. Join only typed due events; preserve unknowns/conflicts. Add semantic activity-date parsing for the observed English/Hungarian forms and explicit timezone handling. Add `tzdata` if choosing Python `zoneinfo` on Windows.
4. Expose one bounded read operation through the existing Moodle controller's ownership pattern. Serialize session use, reject overlapping login/reset work, cancel/discard stale generations, and send only sanitized assignment results/status to the UI. Do not expose the Requests session, raw exceptions, or authenticated HTML. Preserve the browser and Neptun isolation.
5. Add small sanitized **synthetic** fixtures shaped like the observed responses, not saved authenticated pages. Cover JSON-string state; localized `modname`; Topics/Tiles/subsections; duplicate cmids; visible-but-unavailable modules; absent completion; typed due versus expected-completion; action/upcoming omissions; unavailable services; unknown/malformed responses; conflicting dates; English/Hungarian labels; absent opening; undated assignment; expiration/redaction; cancellation/logout/session isolation; Budapest DST and missing timezone data.
6. Validate paging and limits with fixtures before using action-feed pagination in production. Bound detail/fragment requests, cache already fetched course HTML during the operation, and report partial coverage when limits or permission failures occur.
7. Run the imported Moodle fixture suite and existing host Moodle authentication/shell/session-isolation checks, plus the relevant existing Neptun regression checks. Live confirmation should remain a small read-only sample. Do not start legacy live test scripts or restore armed registration tasks as a side effect of validation.

No production tests or dependencies were changed as part of this research-only task. The research validation consisted of the isolated authenticated reads, browser request-name observation, structural comparison, and timezone cross-check described above.

## 8. OPEN QUESTIONS

- **Effective text timezone:** calendar epochs and two HTML due examples agree with Budapest, but the explicit account/site timezone setting was not established. Resolve this before trusting unpaired HTML-only timestamps as exact instants.
- **User/group overrides and extensions:** no known override sample was inspected. Determine how the authenticated user's effective due date differs between calendar, activity header, and submission-status views before resolving conflicts automatically.
- **Dated Tiles assignment:** Tiles identity and an undated detail/fragment were verified. A dated Tiles example is still needed to establish date-block coverage there.
- **Submission status versus assignment existence:** grade-only/undated assignments exist structurally. v0.1 can preserve them as inventory, but distinguishing pending submissions requires additional validated evidence, not title heuristics.
- **Calendar completeness:** action feed pagination and the exact upcoming range/user preference limits were not exercised. The two feeds demonstrably cover different subsets. Do not claim exhaustive deadlines from either.
- **Structured opening timestamps:** none found through the validated methods. A future assignment-specific service could reduce HTML dependence, but its current transport/permissions need evidence; do not provision tokens speculatively.
- **Broader formats and language settings:** English and Hungarian date labels were observed; other translations, all wrapper variants, and a course with genuinely absent opening but present due were not sampled. Null-opening behavior should still be mandatory in fixtures.
- **Full browser trace:** observation was bounded and blocked non-allowlisted ancillary calls. No calendar filter changes, tile clicks, or pagination were performed. Their exact request sequences remain unobserved.
- **Deployment version:** upstream 5.0 source was used only to explain candidate semantics. The installed Semmelweis Moodle version was not independently established; live shapes are the implementation contract for the proposed first patch.

Research stops here. No extractor, assignment model, or new production workflow has been implemented.
