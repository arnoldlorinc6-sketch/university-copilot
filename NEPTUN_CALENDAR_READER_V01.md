# Neptun CalendarReader v0.1

The backend now reads actual dated teaching occurrences from `Calendar/GetCalendarEvents`. It uses the existing Neptun API session and works independently of catalogue enrichment. Planner, Register, registration execution, browser authentication, Moodle and keepalive retain their existing paths. No Academic UI is included.

The product decision in `codex_neptun_calendar_reader_v01.txt` supersedes the research report's timezone recommendation: all accepted source values are **naive Budapest-local wall-clock times**. Source strings are preserved exactly. There are no timezone fields, offsets, conversions or new dependencies. Offset-bearing or malformed source strings are diagnosed rather than converted.

## Files and ownership

- `companion/calendar_api.py`: frozen training/event/result/provenance models, safe GET reads, validation, occurrence deduplication and bounded caches.
- `companion/calendar_controller.py`: asynchronous host-facing service. Every network operation runs in a QThread through the existing `SessionAccess` lock.
- `companion/controller.py`: lazy `SessionController.calendar` property plus reset/shutdown hooks. These are the only changes to an existing production module.
- `calendar_reader_check.py`: explicit synthetic/offline checks; it never signs in or reads the credential file.

The reader neither creates nor closes the Neptun Requests session. `SessionController` and `SessionAccess` retain ownership. A reader/cache belongs to one access object and authentication generation. Logout/reset invalidates it immediately; in-flight results are discarded. Session replacement is also checked by access-object identity. Shutdown waits for the bounded worker to finish. A future host that changes the Neptun training context should call `api.calendar.invalidate()`; refreshed/expired training discovery also clears event caches.

## Host-facing API

Use the controller from the Qt owner thread:

```python
from datetime import date

calendar = api.calendar  # existing authenticated SessionController
calendar.completed.connect(handle_calendar_result)
calendar.list_trainings()
# Once the preceding operation finishes:
calendar.read_classes(date(2030, 9, 2), date(2030, 9, 8))
# Explicit selection and refresh, when idle:
calendar.read_classes(
    date(2030, 9, 2), date(2030, 9, 8),
    training_ids=[selected_training.source_id], refresh=True,
)
```

Dates above are examples, not a stored term/week. Choose the requested dates in the future consumer.

`completed(operation, result, error)` returns:

- `list_trainings`: an immutable tuple of `CalendarTraining` values.
- `read_classes`: a frozen `CalendarRead`, with immutable events, diagnostics and request provenance.
- Failure: `result=None` and a fixed sanitized message. No raw exception or HTTP body is emitted.

Request methods return whether work was accepted. A busy/closed controller rejects another request without queuing it. An unauthenticated request emits a fixed sign-in message. `busy_changed(bool)` and `invalidated()` are available for a later UI. Results invalidated during a read are discarded, not published as a failure or an empty calendar.

Direct `CalendarReader(access, auth_generation)` use is synchronous and belongs on a worker thread. Its public operations are `list_trainings(refresh=False)` and `read_classes(start_date, end_date, training_ids=None, refresh=False)`, with refresh keyword-only. It raises allowlisted `CalendarError` values on request/selection failures.

## Contract and limits

- Inclusive `datetime.date` inputs only, from 1 through 35 calendar days. Datetime inputs and longer/reversed ranges are rejected before network access.
- Request boundaries are `00:00:00.000` through `23:59:59.999` on the requested dates; no extra Monday is fetched.
- All seven visibility flags are explicit: classes true; exams, final exams, online meetings, other events, periods and tasks false.
- Training IDs are dynamically discovered through `Calendar/GetStudentTrainings`. Exactly one active training is preferred by default. Zero/multiple active entries require explicit selection. Explicit selections must be nonempty and belong to the current discovered list; multiple IDs use sorted indexed parameters. No active-training switch is performed.
- Only integer event type 0 is accepted. Required occurrence/training/subject/course IDs and valid ordered start/end values are checked. Rows for unrequested trainings or outside the requested full-day range are excluded with diagnostics.
- Optional display fields do not suppress an event. Empty tutors/rooms are valid. Course codes retain leading zeros; tutors and locations remain display strings. Optional missing flags remain unknown rather than becoming false. Webex values remain nullable scalar metadata, with no join URL or meeting action.
- Identity is scoped by the reader's account/session, training ID and class-instance ID. Identical normalized duplicates collapse; conflicting versions of one occurrence are all excluded with a diagnostic. Separate occurrences sharing a course remain separate.
- Results sort by local start/end, subject name, course type/code, occurrence ID and training ID.
- No catalogue lookup is performed. An unresolved subject/course mapping never removes an otherwise valid Calendar occurrence.
- `complete` plus an empty event tuple means a successful empty response. `partial` means rows or optional values needed diagnostics; it can also contain zero usable events. A request failure always returns/raises an error instead.
- Caches live for 60 seconds and retain at most eight range results per reader. Keys include authentication generation, sorted training IDs, inclusive range and the fixed visibility contract. Explicit refresh bypasses both training and event caches. Failed refreshes evict cached coverage; no stale fallback is returned. Successful empty refreshes replace prior events.
- Network reads have a 15-second timeout and redirects disabled. HTTP auth failures, redirects/unexpected final endpoints, network failures, malformed envelopes/notifications and business failures produce fixed messages. Only normalized allowlisted data crosses the controller signal.

The endpoint's researched containment behavior still applies: this interface requests full days, not arbitrary intersecting time windows. Cross-midnight/multi-day coverage and padded overlap semantics are not implemented. Do not claim guaranteed discovery of an event spanning outside the fetched range. Online-class inclusion with the separate online visibility flag disabled, waiting-list meaning, and cancellation/move semantics retain the research limitations. No exception or enrolment status is invented.

## Validation

Run the new offline suite explicitly:

```powershell
.\.venv\Scripts\python.exe calendar_reader_check.py
```

The suite covers training ambiguity and scope, canonical parameters, immutable models, envelope/error sanitation, required and optional fields, exact naive times, occurrences and duplicate conflicts, deterministic order, missing catalogue enrichment, cache expiry/refresh/empty results, worker responsiveness and serialization, and reset/replacement/shutdown races.

Validation completed: **58 new Calendar checks and 253 existing regression checks passed (311 total)**.

| Explicit suite | Passed |
|---|---:|
| `calendar_reader_check.py` | 58 |
| `login_integration_check.py` | 7 |
| `browser_login_check.py` | 12 |
| `synced_login_check.py` | 11 |
| `keepalive_check.py` | 16 |
| `browser_keepalive_check.py` | 9 |
| `keepalive_diagnostic_check.py` | 5 |
| `subject_lookup_check.py` | 18 |
| `planning_check.py` | 37 |
| `registration_check.py` | 45 |
| `preset_check.py` | 50 |
| `startup_auth_check.py` | 5 |
| `moodle_parallel_check.py` | 26 |
| `moodle_shell_check.py` | 6 |
| `ui_smoke_check.py` | 6 |

The browser login, browser keepalive, Moodle parallel-authentication and shell suites initially could not load local WebEngine fixture pages under the sandbox. Their approved reruns outside the sandbox all passed; they used synthetic local pages, not live university authentication. No test or browser-authentication code was changed to obtain those passes.

`compileall` passed for `companion`, `planner`, `moodle_acquisition`, `moodle_acquisition_tests`, the new check module, and the main Neptun app/API/session modules. Final checks confirmed that the new reader has no write request, session creation, catalogue dependency or time-conversion import. Broad legacy live-test discovery was not used.

## Read-only live acceptance checklist

No live sign-in or server read was performed for this implementation patch. The prior research established the deployment behavior; the checklist below validates the new reader through an existing authenticated host session when a developer invokes the controller API.

1. Sign in normally, without changing authentication or keepalive settings. Call `api.calendar.list_trainings()` and confirm the selected active training is discovered dynamically.
2. Read a selected full week with `api.calendar.read_classes(start_date, end_date)`. Compare the count with Neptun's visible Calendar over exactly those dates, excluding its extra-Monday overfetch.
3. Compare several normalized classes with the Calendar: subject, course type/code, tutor, room and local start/end. Confirm the displayed clock values equal the source values.
4. Repeat with `refresh=True` so the test reaches the server rather than the cache. Confirm matching occurrences retain `source_event_id`.
5. Read a partially overlapping full-day window. Confirm shared occurrences keep their IDs and different dated occurrences of the same course have different IDs.
6. Confirm a Calendar class remains in results even if the existing catalogue search cannot resolve its subject/course.
7. Reset/logout during a read; confirm its result is discarded. Sign in normally again and confirm fresh training discovery and no previous-session cached rows.
8. Confirm Calendar uses only the two read endpoints, does not call a registration/calendar write endpoint, and leaves Planner/Register behavior unchanged. Keep diagnostics limited to fixed statuses and normalized class fields; do not capture auth headers or raw bodies.
