# Neptun Calendar research

Research date: 2026-09-28. Scope: the current Semmelweis deployment and this account's classes, primarily September 28–October 4, with bounded checks through November 1. No production implementation is included.

**Recommendation:** use `Calendar/GetCalendarEvents` as the proposed primary source of actual, dated teaching occurrences in Academic v0.1. It matched all 12 rendered classes in the selected week. Identity joins succeeded for four subjects and six signed courses. This supports a small read-only reader, subject to explicit limitations: timezone authority, schedule-change semantics, and uncommon class types remain unverified. Keep the existing Planner/Register catalogue sources intact.

## 1. CURRENT CODE FINDINGS

| Existing code | Finding and reuse boundary |
|---|---|
| `neptun_api.py:51`, `get_student_trainings` | Already reads `Calendar/GetStudentTrainings`. Maps `studentTrainingId`, `studentTrainingName`, and `actualStudentTraining`. This is the appropriate dynamic discovery endpoint. |
| `companion/controller.py:72`, `SessionController` | Owns the authenticated Neptun Requests session and its generation. Login verifies training access, but public `ConnectionState` retains only the active training name, not its ID. |
| `companion/session_access.py:5`, `SessionAccess` | Serializes access to the existing session and supports retirement/deferred cleanup. A future Calendar worker should use this boundary, without creating or sharing browser authentication. |
| `neptun_api.py:84`, `get_calendar_events` | Existing legacy Calendar helper builds indexed training parameters and visibility flags. Its defaults enable non-class categories; a classes reader needs an explicit contract. |
| `neptun_api.py:200`, `_normalize_calendar_event` | The legacy event-ID fallback omits `classInstanceId`. It preserves the entire raw row and produces naive datetimes from naive strings. Reusing this normalizer unchanged would lose class identity and expose unnecessary payload. |
| `neptun_api.py:238`, `_format_calendar_boundary` | Date-only boundaries become midnight / 23:59:59.999. This is formatting behavior, not evidence of server boundary semantics. |
| `neptun_api.py:6`, `get_upcoming_events` | Reads the separate Dashboard aggregation. Its counts and summarized scope are not a substitute for a requested Calendar interval. |
| `companion/subject_api.py:69`, `SubjectApi` | Existing read adapter validates envelopes and normalizes errors. Private subject rows hold IDs and request context; public `Subject`/`Course` models expose display data rather than GUIDs. |
| `planner/reader.py:16`, `PlanningReader` | Retains private ID/reference mappings. Registered timetable coverage depends on searched catalogue categories, semesters and page scope. `classInstanceInfos` describes weekly meeting information, not the dated Calendar occurrence list. |
| `companion/keepalive.py:27`; `neptun_session.py:125` | Existing keepalive refreshes the API session through its owner and then performs a Calendar activity read. `GetNewAllAppointmentInvitations` is an activity check, not a class datasource. |
| `companion/week_calendar.py` | Displays proposed local Planner options; it is not an actual Neptun Calendar acquisition layer. |

The old `neptun_api.py` helpers can include raw HTTP bodies in exceptions and use Requests' default redirect behavior. A new reader should follow the safer `SubjectApi` pattern instead of forwarding those exceptions or raw rows.

**Training ownership:** keep a private training list/selection in a future Calendar service attached to `SessionController`, keyed to the API authentication generation. Invalidate it on logout, session replacement, or an observed training-context change. Do not add credentials or browser state to a Calendar model. Do not make Moodle own or supply this information.

**Research execution:** after normal user-driven sign-in, research used only allowlisted GET reads, with at least 700 ms between completed API requests and the next request. There were 45 successful diagnostic API reads across two successful passes, including 29 Calendar requests. An earlier delayed attempt received HTTP 401 and was stopped; normal sign-in was repeated. The temporary research host did not load presets, registration execution, or Planner. No production authentication/keepalive behavior, registration state, calendar items, or saved filters were changed. No credentials, auth headers, cookies, raw authenticated HTML, or raw error bodies are included in this report.

Narrow frontend inspection used the deployed public [Calendar bundle](https://neptunweb.semmelweis.hu/hallgato/chunk-JOZTJKRF.js), [calendar library bundle](https://neptunweb.semmelweis.hu/hallgato/chunk-DX5TJNR7.js), and [shared request/date bundle](https://neptunweb.semmelweis.hu/hallgato/chunk-IVN2VXRW.js). These are deployment-specific observations, not a vendor-supported API specification.

## 2. ENDPOINT CONTRACT

**Method/path:** `GET /hallgato/api/Calendar/GetCalendarEvents`, through the existing authenticated Neptun Requests session.

Canonical classes-only construction:

```text
startDate=2026-09-28T00:00:00.000
endDate=2026-10-04T23:59:59.999
studentTrainingIds[0]=<dynamically discovered active training ID>
isClassesVisible=true
isExamsVisible=false
isFinalExamsVisible=false
isOnlineMeetingsVisible=false
isOtherEventsVisible=false
isPeriodsVisible=false
isTasksVisible=false
```

Use a parameter dictionary/list, allowing Requests to encode brackets. For multiple explicitly selected trainings, append indexed keys `[1]`, `[2]`, etc. Validate that every selected ID came from training discovery in the current session. Reject an empty selection locally rather than relying on server defaults. Send local-looking, offset-free boundaries deliberately; do not derive them by converting to UTC or silently attaching an offset.

These parameters are the proposed reader's required contract and reproduce the observed UI flags. Their individual server-side requiredness was not exhaustively tested. Omitting training IDs returned the same 12 events for this single-active-training account; that does not establish a safe default for other accounts. Omission of dates/individual visibility flags and invalid IDs was not tested.

Successful responses were HTTP 200 objects with `data` and `notification`; `data` was an array. No pagination/count keys appeared in the envelope. Empty results were valid arrays. The future reader must still validate notification failures, row types, required fields, and HTTP status.

Observed fields across the 61-event five-week sample:

| Field | Observed JSON type/nullability | Notes |
|---|---|---|
| `classInstanceId` | string, never null | 61 distinct values. |
| `subjectId` | string, never null | Subject identity; several joins verified below. |
| `courseId` | string, never null | Shared by separate occurrences of a course. |
| `studentTrainingId` | string, never null | All matched the dynamically discovered active training. |
| `curriculumId` | string, never null | Preserve as Neptun metadata; equivalence to catalogue curriculum fields was not tested. |
| `curriculumTemplateLineId` | string or null | Null in 15 of 61 rows; must be optional. |
| `startDate`, `endDate` | string, never null | Offset-free ISO-like datetime strings, second precision in this sample. |
| `name` | string | Subject display name. |
| `courseType`, `courseCode` | string | Both lecture and practical observed; preserve leading zeros in codes. |
| `courseTutor` | string | Empty in 10 rows; nonempty in 51. Do not presume a structured tutor list. |
| `rooms` | string | Not an array of room objects. The UI can display a room code or no location. |
| `isOnline` | boolean | False throughout this sample. |
| `onWaitingList` | boolean | False throughout this sample. |
| `fromOtherTraining` | boolean | False throughout this sample. |
| `webexMeetingId` | null | No non-null example was available; its concrete non-null JSON type remains unverified. |
| `eventTypeId` | integer | Always 0 in these classes-only responses. |

Every listed key was present in every sampled row. That is observed coverage, not a promise that future responses cannot omit or null other fields.

The deployed Calendar frontend explicitly maps `eventTypeId=0` to `Class`, and uses `classInstanceId` when opening class details. This verifies the class discriminator independently of the names or course-type strings. A future classes reader should diagnose unexpected event types rather than infer their class membership. [Deployed Calendar implementation](https://neptunweb.semmelweis.hu/hallgato/chunk-JOZTJKRF.js).

## 3. IDENTITY JOIN RESULTS

**Training:** `GetStudentTrainings` returned one entry, “Orvos (osztatlan)”, with `actualStudentTraining=true`. All sampled events referenced that entry. The endpoint returns a list, the query accepts indexed training IDs, and the frontend supports enabled training selections; multiple available trainings are supported structurally, but were not available for a live test. The frontend also compares training IDs against its current training context. Do not assume that every returned training is active, or that every account has exactly one entry.

**Subject/course joins:** resolved the term `2026/27/1` through `SubjectApplication/Terms`. Queried `SchedulableSubjects` with the existing category-1 read parameters, and used each matched subject's own `termId`, `curriculumTemplateId`, `curriculumTemplateLineId`, and `id` for `GetSubjectsCourses`. Comparisons used exact underlying IDs; display names were only corroborating evidence and search inputs.

| Subject | Calendar `subjectId` = catalogue `id` | Calendar `courseId` = course `id` | Registration evidence |
|---|---|---|---|
| Makroszkópos anatómia és fejlődéstan I. | Verified | Elmélet `002`; Gyakorlat `15` | Subject registered; both matched courses `isSigned=true`. |
| Orvosi biofizika I. | Verified | Elmélet `00`; Gyakorlat `15` | Subject registered; both courses signed. |
| Testnevelés I. | Verified | Gyakorlat `15` | Subject registered; matched course signed. |
| Orvosi terminológia | Verified | Gyakorlat `15` | Subject registered; matched course signed. |

All six matched course rows also had `subjectId` equal to their catalogue parent's ID. All four subject names matched their Calendar names. No ID mismatch was found among these verified relationships.

**Coverage limitation:** the first broad catalogue request (`firstRow=0`, `lastRow=50`) returned 51 rows and covered only two Calendar subjects. Focused title queries increased verified coverage to four of the selected week's six subjects. `Bevezetés a betegellátásba` and `Orvosi kémia` did not obtain an exact-ID match in this category-1 research scope. This is an unresolved catalogue-scope/join gap, not proof of either matching or incompatible IDs. Broader category/curriculum coverage was not inferred. Actual Calendar events must not be dropped merely because catalogue enrichment is unavailable.

**Occurrence identity:** all 12 events retained their IDs and complete raw-row equality on an immediate repeat. A partially overlapping window repeated six occurrences with unchanged IDs and rows. The two-week response contained all 12 + 13 events of its separate weeks. Across five weeks, one anatomy lecture course had 10 occurrences with 10 different IDs, and its practical course had 15 with 15 different IDs. Individual weekly courses likewise had distinct IDs for distinct dates.

This supports `classInstanceId` as the source occurrence identifier. Scope storage/deduplication by source deployment/account/training as well; global uniqueness across accounts or trainings was not tested. The frontend itself constructs a rendering key using occurrence identity, training, and start time. Do not substitute course ID, title, or weekday/time for occurrence identity. Stability after an administrator moves, deletes, or recreates a class remains unverified.

## 4. DATE / RANGE SEMANTICS

| Requested dates (full days unless stated) | Returned classes |
|---|---:|
| September 28–October 4 | 12 |
| Same week repeated | 12 |
| September 28–October 5, matching the UI request | 15 |
| September 30–October 6 | 12 |
| October 5–11 | 13 |
| September 28–October 11 | 25 |
| October 12–18 | 12 |
| October 19–25 | 12 |
| October 26–November 1 | 12 |
| September 28–November 1 | 61 |
| September 28 midnight–October 5 midnight | 12 |

The five weekly counts sum to 61, matching the five-week read; checked overlapping portions had unchanged IDs and rows. The third week's 12 rows also exactly matched its five-week subset in the final pass. No duplicate occurrence IDs or observed truncation occurred. Calendar response times were 344–671 ms in these probes, excluding deliberate pacing. A five-week response exceeding 50 events also shows that the catalogue's 50/51-row scope is not a demonstrated Calendar cap.

One week is a UI choice, not an observed endpoint restriction. Requests from a zero-length interval up to approximately 35 days were accepted. Zero-length returned no rows. Larger ranges, a true maximum, server load behavior, undocumented caps, and account-dependent truncation remain unverified; no whole-year stress test was performed.

**Boundary experiment:** tracked the September 28 anatomy lecture, 12:00–12:45. The table states whether that particular occurrence was returned.

| Query interval that day | Occurrence returned? |
|---|---|
| 12:00:00.000–12:45:00.000 | Yes |
| 12:00:00.000–12:45:01.000 | Yes |
| 12:00:00.000–12:44:59.999 | No |
| 11:00:00.000–12:44:59.999 | No |
| 11:00:00.000–12:00:00.000 | No |
| 12:00:00.001–12:45:00.000 | Yes |
| 12:00:01.000–12:45:00.000 | No |
| 12:30:00.000–12:45:00.000 | No |
| 12:01:00.000–12:44:00.000 | No |
| Starting at 12:45 or just after it | No |

The evidence supports **full-event containment**, with inclusive equality at second-aligned start/end boundaries, rather than arbitrary interval intersection. The 1-ms start discrepancy shows that precise subsecond comparison/rounding is not established. Do not depend on millisecond precision. A query starting “now” midway through a class may omit that class.

The end-of-day `.999` suffix is not necessary for the sampled daytime events: the following midnight returned the same selected-week rows. This does not prove behavior for midnight-ending or cross-midnight classes. Prefer full-day requests, with bounded adjacent-day padding when the consumer needs overlap semantics, followed by local filtering and ID deduplication. A one-day padding policy would itself need a documented duration limit; it cannot guarantee discovery of arbitrarily long events.

**UI overfetch:** the observed September 28–October 4 weekly view requested `endDate=2026-10-05T23:59:59.999`. The frontend takes its view range and sets the range-end date to the end of that day. This returned three next-Monday events in addition to the visible week's 12. Compare API data after clipping to the displayed week, not the raw overfetched count. [Deployed range construction](https://neptunweb.semmelweis.hu/hallgato/chunk-JOZTJKRF.js).

**Timezone:** all sampled source strings lacked an offset. The shared request serializer subtracts the browser timezone offset before ISO serialization and removes `Z`, thereby transmitting local wall-clock components. Calendar passes source start/end strings into its rendering library; the inspected library defaults to local time, and Calendar does not set an explicit IANA timezone. The actual research browser reported `Europe/Budapest`, and its rendered times matched the source clock values. [Request/date serializer](https://neptunweb.semmelweis.hu/hallgato/chunk-IVN2VXRW.js), [rendering defaults](https://neptunweb.semmelweis.hu/hallgato/chunk-DX5TJNR7.js).

This establishes frontend wall-clock handling, **not an authoritative server/site timezone**. No explicit Neptun IANA setting or offset-bearing class timestamp was obtained. Browser timezone is environmental evidence only.

The October 19–25 and October 26–November 1 windows straddle Budapest's autumn transition; corresponding courses kept the same naive clock times. No transition-hour class or source UTC offset was available. This is consistent with a local teaching schedule but cannot distinguish a named timezone from other wall-clock conventions.

Until source timezone authority is established, preserve original datetime strings and parsed naive values with `timezone_status=unverified`. Do not append `Europe/Budapest`, use fixed UTC+02, or treat the workstation setting as server authority. The earlier user-approved Moodle timezone policy does not constitute Neptun deployment evidence for this research.

## 5. UI / API COMPLETENESS

Read only rendered Calendar event text and day-column dates after the user opened the week. Compared multisets of `(subject name, calendar date, start time, end time)` against the separate Requests API response, normalizing display zero-padding.

**Result: 12 API events = 12 rendered events; all 12 matched, with no missing or extra items.** Monday through Thursday each showed three occurrences; Friday through Sunday showed none. No duplicate class IDs occurred. Room labels were visible for several UI classes; API room-string equality was not separately tested.

The browser request had `isClassesVisible=true` and all six other visibility flags false, exactly matching the research request. The frontend directly maps its enabled filter selections to those flags. A separate request with **all seven flags false** returned an empty array. Every returned row in the classes-only sample had event type 0. This verifies the clean classes contract for the observed in-person sample; inclusion of an actual online teaching class while `isOnlineMeetingsVisible=false` still needs an online fixture/live example.

The eight-day UI request returned 15 API rows, but only the selected seven days were rendered. This is explained overfetch, not a three-class omission.

Completeness is established against the currently rendered weekly Calendar, not against every registered subject, all future teaching, or a university-wide source of truth. In particular, a registered course can have no occurrence in a particular week. Do not synthesize missing events from a recurring catalogue timetable and present them as Calendar-confirmed classes.

## 6. SPECIAL CASES

| Case | Status | Evidence and recommendation |
|---|---|---|
| In-person lecture | Verified | Anatomy `002` and biofizika `00` yielded dated lecture occurrences. |
| In-person practical | Verified | Several Gyakorlat courses yielded dated occurrences. |
| Online class | Partially observed in frontend only | No live `isOnline=true` row. Frontend gives online events a visual pulse/Online indication and supplies `classInstanceId` plus `webexMeetingId` to `Calendar/GetCourseDetails`. Preserve the flag; do not infer online status from room text. |
| Webex join information | Unverified live | All `webexMeetingId` values were null. The ID is passed to a details endpoint; it is not itself a meeting URL. Neither the actual details payload nor a class join URL was verified. Do not construct a URL or implement joining. |
| Waiting-list class | Unverified live | All `onWaitingList=false`. Frontend preserves the flag, but the explicit waiting-list subtitle found in inspected code concerns exams. That does not establish class semantics. Preserve it as metadata and distinguish true/false/unknown; do not promote a waiting-list class to confirmed enrolment. |
| Other training | Partially observed in frontend only | No live `fromOtherTraining=true` row. Frontend dims such events and prompts for a training switch before details. Preserve this flag and training ID; a background reader must not switch the user's active training. |
| Cancelled class | Unverified | No known cancellation or cancellation/status field observed. Absence from a subsequent query must not automatically mean cancellation. |
| Moved/rescheduled class | Unverified | No known before/after change was available. Identity retention/replacement and disappearance semantics need paired captures of a real move. |
| Substituted tutor | Unverified | `courseTutor` exists, sometimes empty. No known substitution pair was available. |
| Changed room | Unverified | Room strings and UI locations exist, but no known room-change pair was available. |
| One-off/non-weekly class | Partially observed | Orvosi kommunikáció, Gyakorlat `15`, appears on October 9, 08:00–10:15, and only once within the five-week sample. This verifies week-specific occurrence availability, not that the class is globally one-off or a rescheduled replacement. |

The additional communication class explains the 13-event second week versus 12 in each other sampled week. Calendar therefore already provides more precise week-specific presence than blindly repeating a weekly pattern.

No cancellation, move, tutor-change, room-change, or recurrence classification should be guessed from subject text. Suitable future evidence is a known changed occurrence captured before and after the change, with its source IDs and relevant fields compared privately.

## 7. PROPOSED TeachingEvent MODEL

| Normalized field | Source / handling |
|---|---|
| `source` | Constant `neptun`. |
| `source_event_id` | Required nonempty `classInstanceId`. Keep as opaque text. |
| `source_instance` | Deployment/account scope, held through existing local account/session context. No auth material. |
| `training_source_id` | `studentTrainingId`; retain even in a single-training v0.1. |
| `subject_source_id` | `subjectId`; verified opaque joins where available. |
| `course_source_id` | `courseId`; never use alone as an event ID. |
| `subject_name` | `name`, safely displayed as text. |
| `course_type` | Original `courseType`; no LLM classification. |
| `course_code` | Original string `courseCode`, including leading zeros. |
| `tutor_display` | `courseTutor`, optional/empty allowed. Defer structured `tutors[]` until separator/identity semantics are verified. |
| `location_display` | `rooms`, optional/empty allowed; currently a string, not room objects. |
| `source_start`, `source_end` | Original validated datetime strings. |
| `starts_at`, `ends_at` | Parsed source-local naive datetimes while timezone is unverified. Do not label these UTC instants. If the shared model requires aware values, keep its instant fields unset and carry explicit local datetime fields instead. |
| `source_timezone`, `timezone_status` | Currently null and `unverified`. An eventual verified IANA zone must retain its evidence provenance. |
| `is_online` | `isOnline`; unknown if unavailable, rather than silently false. |
| `waiting_list` | `onWaitingList`, with unknown distinct from false. |
| `from_other_training` | Same-named source flag, with training ID retained. |
| `neptun_metadata` | `eventTypeId`, nullable `curriculumTemplateLineId`, `curriculumId`, and nullable `webexMeetingId`; no raw payload or fabricated join URL. |
| `provenance` | Endpoint, requested range, classes-only flags, acquisition time, authentication generation/cache scope, and sanitized normalization diagnostics. |

Require valid occurrence identity and start/end structure for a usable event. Missing/invalid essential values produce a sanitized partial-result diagnostic; do not silently invent identities or substitute catalogue times. Treat optional display metadata as optional rather than suppressing the class.

Preferred deduplication key: `(source deployment/account scope, training_source_id, classInstanceId)`. Keep start/end as mutable event data. If the same key appears with inconsistent data during a read, report the inconsistency rather than silently discarding it. Cross-training duplicate semantics need further evidence before merging across training scopes.

Do not add a claimed `cancelled`, `rescheduled`, or `confirmed_registration` value without supporting evidence. Unknown-timezone events may still be displayed as source-local wall times, but cannot safely be compared as absolute instants with other systems yet.

## 8. PRODUCTION READER PLAN

The smallest next patch, after review:

1. Add a dedicated read-only module such as `companion/calendar_api.py` with `CalendarReader.list_trainings()` and `read_classes(start_date, end_date, training_ids)`. Reuse the existing SessionAccess boundary and safe request/envelope conventions; do not refactor authentication or the catalogue adapters.
2. Attach a small Calendar controller/service lazily to the existing Neptun `SessionController`. Execute reads off the Qt UI thread and discard stale results after session-generation changes. Never depend on Moodle or browser authentication material.
3. Discover active training dynamically. Support one explicitly validated active selection first; retain list-aware interfaces. If selection is ambiguous, require a selection instead of guessing. Defer multi-training merging until tested.
4. Make all visibility flags explicit. Validate type 0 and required fields, preserving optional metadata. Return typed normalized rows and sanitized diagnostics, not raw responses. Calendar rows do not need a catalogue match to remain useful; catalogue enrichment is optional.
5. Use bounded full-day/week fetches and a short-lived cache keyed by deployment/account generation, sorted training selection, normalized range, and flag contract. Invalidate on logout/session replacement/training change and allow explicit refresh. Successful empty results must replace old coverage; failed reads must not masquerade as empty calendars. Mark retained cached data stale on error.
6. For a consumer asking for intersecting events, fetch a documented padded range then apply local half-open overlap filtering. Explicitly address containment behavior, precision and maximum event duration in tests. Do not copy the frontend's extra-Monday range blindly.
7. Preserve source-local datetimes with timezone-unknown provenance until a supported Neptun timezone authority is established. No silent timezone conversion is part of this recommendation.
8. Use the existing auth-expiry behavior: a Calendar 401/403 becomes a fixed “sign in again” result, not raw server text, an empty successful timetable, an automatic login loop, or evidence that the browser session is invalid. Leave existing refresh/keepalive ownership untouched. Timeouts, redirects, malformed JSON, unexpected envelopes/types and source notification errors must also be sanitized.
9. Add focused offline fixtures for training selection/invalidation, four-subject/six-course joins, repeated and overlapping occurrence IDs, nullable fields, string room/tutor data, split consecutive lecture instances, the 12/13-event week variation, range containment and subsecond uncertainty, classes-only filtering, UI-week clipping, timezone preservation, and sanitized failure/partial/stale results. Treat unknown online/waitlist/cancellation cases as unverified fixtures until real evidence is available.

The Calendar reader should not mutate filters, switch the active training, join meetings, alter events, change course registration, or replace Planner/Register's existing data paths. No exams/tasks support, unified Academic UI, cross-system mapping, or registration execution is included in this research or proposed minimal reader.

## 9. OPEN QUESTIONS

1. Which server/user/site setting authoritatively establishes the source timezone? What happens for a class near a DST transition or when the browser is in another zone?
2. Does `classInstanceId` survive a move, cancellation/reinstatement, or administrative recreation? How are removals distinguished from temporary visibility/session/range problems?
3. Can online teaching events appear when only `isClassesVisible=true`, or is the separate online flag additionally required for some teaching occurrences?
4. What are the actual non-null Webex value/details types, waiting-list class behavior, and multiple-training duplicate/selection semantics?
5. What is the true maximum safe interval/event count? Are there undocumented truncation limits or pagination mechanisms outside this 61-event sample?
6. What are exact subsecond comparison rules and cross-midnight/multi-day containment semantics? How much padding can be justified for a guaranteed overlap contract?
7. Which additional category/curriculum scope resolves the two remaining selected-week subject joins? No equality or mismatch is claimed for those subjects yet.
8. What do before/after payloads look like for a known room change, tutor substitution, cancellation and reschedule? Does the once-observed communication class repeat outside the sampled five weeks?

These limitations do not undermine the verified match to the selected visible Calendar. They limit broader claims about timezone-aware instants, every registered course, exception handling, and completeness beyond the tested scope.
