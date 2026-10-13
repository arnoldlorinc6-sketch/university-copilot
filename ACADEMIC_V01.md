# Academic Core + UI v0.1

Copilot now has **Keepalive / Plan / Register / Academic**. The existing three top-level surfaces remain Neptun / Moodle / Copilot. Academic loads on first opening, displays registered Neptun subjects for a chosen term, and shows the selected subject's dated Calendar classes alongside assignments from its confirmed Moodle course. The registered-courses correction replaces the original bounded catalogue inventory with `RegisteredCourses/GetRegisteredCourses` and fixes Moodle candidates to consume the existing client's list return type.

## Use

1. Sign in normally, open Copilot → Academic, and choose the term and subject.
2. Check the Moodle course selector. Exact normalized name matches appear first as “Suggested”; other enrolled courses remain available for manual selection.
3. Select the correct course and click **Confirm binding**. Suggestions never save automatically.
4. Use **Change binding** or **Remove binding** to edit that local association. No Moodle or Neptun data is changed.
5. Navigate Classes with Previous/Next week; refresh either section independently.

An unbound subject can still show Classes. A bound course missing from Moodle discovery remains stored and is marked unavailable; Academic does not choose a replacement. If discovery itself fails, the binding is marked unverified, not missing. Partial assignment coverage is shown as a warning, including when no usable tasks were returned.

## Implementation and ownership

- `academic/models.py`: small frozen subject, binding, class, task and section models. Neptun subject ID anchors identity; bindings also carry the term.
- `academic/bindings.py`: deterministic name suggestions and atomic metadata persistence.
- `companion/registered_courses_api.py`: narrow GET-only RegisteredCourses adapter, typed immutable course metadata, response validation and allowlisted errors. It uses the existing SessionAccess and no new session.
- `academic/sources.py`: registered-subject inventory grouped by `subjectId`, with duplicate/conflict handling. `RegisteredCourses/GetTerms` supplies this module's term identifiers; no subject catalogue or curriculum traversal is used. Catalogue numeric IDs are not substituted for Registered Courses term IDs.
- `academic/service.py`: source aggregation, independent loading/error states, binding operations and stale-result rejection. Neptun reads run on workers using the existing SessionAccess. CalendarReader supplies Classes exclusively; no recurrence or classInstanceInfos fallback is added.
- `companion/academic_view.py`: native subject list and Classes/Tasks tables consuming Academic models only.
- `companion/moodle_controller.py`: an asynchronous enrolled-course read consuming `MoodleClient.list_courses()` as a list, plus ticketed assignment completion serialized with the controller's existing operations. Existing assignment inspector signals retain their behavior. Academic reuses the existing assignment reader and its evidence hierarchy.
- `companion/controller.py`: reset notification for invalidating Academic's Neptun reads.
- `companion/window.py`: fourth Copilot tab, lazy activation, host-owned service wiring and shutdown cleanup. The first tab's label becomes Keepalive; Plan/Register positions stay unchanged.

The existing controllers retain Requests session ownership. Academic creates no sessions, owns no credentials, performs no hidden login, and copies no authentication material. Browser profiles, login protocol, keepalive, Planner, Register and registration execution retain their existing paths. Source requests are read-only; Moodle may use the existing reader's read-only AJAX POST calls.

Worker results are checked against authentication generations and current selection/binding revisions. Old results cannot replace a newer selection. Neptun invalidation clears Classes but preserves independent Moodle Tasks; Moodle invalidation clears Tasks but preserves Classes. Shutdown cancels queued work and drains running Neptun reads before releasing workers. Moodle reads retain their existing controller lifecycle.

## Storage and matching

Default file: `%LOCALAPPDATA%\UniversityCopilot\Academic\bindings.json` (fallback: the user's AppData/Local directory).

The version-1 document contains a `bindings` array, allowing a later one-to-many schema. Version 1 permits one primary binding per Neptun subject and term. Each record contains a binding ID, source IDs, display names, term, created/updated timestamps, primary role and user-confirmed status/provenance. No raw payloads, credentials, cookies, tokens, SAML data, sesskeys or session objects are stored.

Writes use a same-directory temporary file, flush/fsync and atomic replacement. In-memory records change only after replacement succeeds. Invalid existing files are preserved and reported with a sanitized error. Bindings survive logout and application restart; current course availability is verified again after Moodle discovery. Changing the inventory source does not rewrite bindings. Matching subject IDs retain their bindings. Unmatched IDs remain on disk and are exposed as unavailable metadata after a complete inventory, or unverified after a partial inventory; the subject pane shows a preservation notice. They are never deleted or reassigned automatically.

Suggestions use Unicode normalization, casefolding, punctuation and whitespace normalization followed by exact equality. Roman numerals, language, lecture/practice and year/semester qualifiers remain meaningful. Differently qualified names may therefore require manual selection. Ambiguous matches remain separate choices; there is no numeric confidence score or LLM matching.

## Coverage limits

- Subject discovery calls `RegisteredCourses/GetRegisteredCourses` with the dynamically discovered `request.termId` and `sortAndPage.subjectName=asc`. There is no Academic catalogue paging, curriculum limit, or `isRegistered` filtering. Each returned subject ID appears once even when it has lecture and practical rows, no timetable text or no Calendar occurrences.
- Identical normalized rows are deduplicated. Conflicting course variants remain source metadata with a diagnostic. Conflicting subject names use an explicit conflict label; conflicting codes are left blank. Partial/malformed rows produce a warning, never a misleading complete-empty result. A successful empty array is a valid empty inventory.
- Classes join Calendar events by Neptun subject ID. Calendar supplies concrete dates for the chosen week; choosing an inventory term does not manufacture a historical timetable. Classes preserve CalendarReader's Budapest-local wall-clock values and occurrence identities. Registered-course timetable text is never used to synthesize events.
- Moodle task opening/due values are preserved exactly from the existing reader, including its existing Budapest handling. Missing dates remain unavailable. Inconsistent or wrong-course task records are excluded with partial coverage.
- A successful empty Calendar window means no returned classes in that window. A complete empty Moodle result means no assignments returned; a partial empty result does not make that claim.

## Offline validation

The previous v0.1 validation passed 513 tests. The correction adds RegisteredCourses contract checks and expands Academic integration checks; see `ACADEMIC_REGISTERED_COURSES_FIX.md` for the current run. Explicit check scripts are used rather than legacy live-test discovery:

| Check | Tests |
| --- | ---: |
| academic_check.py | 56 |
| registered_courses_check.py | 28 |
| calendar_reader_check.py | 58 |
| subject_lookup_check.py | 18 |
| planning_check.py | 37 |
| registration_check.py | 45 |
| preset_check.py | 50 |
| moodle_assignments_check.py | 16 |
| moodle_auth_check.py | 12 |
| moodle_package_check.py | 152 |
| login_integration_check.py | 7 |
| synced_login_check.py | 11 |
| startup_auth_check.py | 5 |
| keepalive_check.py | 16 |
| ui_smoke_check.py | 6 |
| moodle_parallel_check.py | 26 |
| moodle_shell_check.py | 6 |

Academic checks cover immutable normalization, identity/term separation, deduplication, atomic persistence/restart, metadata sanitization, suggestions without automatic binding, stale bindings, Calendar-only occurrence joins, task date preservation, partial versus empty results, source independence/logout, late callbacks, responsive UI, binding controls, inspector isolation, shutdown and read-only source calls. Synthetic UI rendering was inspected using fixture data. No live account or registration operation was used for these checks.

`compileall` also passed for academic, companion, planner, moodle_acquisition, the new/updated UI checks and neptun_app.py.

## Manual acceptance checklist — pending live validation

1. Open Copilot → Academic and verify Keepalive / Plan / Register remain available and top-level navigation is unchanged.
2. Verify the current-term subject list against Neptun Registered Courses, with one subject per ID. Subjects without Calendar events must remain present; partial/conflicting source records must show a warning.
3. Select an unbound subject; check suggestions and manual Moodle course choices.
4. Confirm the correct binding, restart the app, sign in normally and verify it is restored without another confirmation.
5. Compare the selected subject's Classes with Neptun Calendar for the same week, including multiple occurrences, room/tutor and online status where supplied.
6. Compare its Tasks and dates with the existing Moodle assignment inspector.
7. Switch subjects and weeks during reads; verify the latest selection remains displayed.
8. Verify a subject without a Moodle binding still shows Classes, and an empty week has an explicit window-specific message.
9. Verify Moodle failure does not remove Classes and Neptun failure does not remove independent Tasks.
10. Change/remove a binding and verify task selection changes locally. A missing enrolled course must stay unavailable rather than silently remap.
11. Confirm read-only activity: no registration, calendar-edit or task-write endpoint is called.

No conversational assistant, lecture/audio integration or consequential action is included.
