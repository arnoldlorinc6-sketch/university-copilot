# Academic registered-courses correction

Academic now gets its subject inventory from Neptun Registered Courses, not the first catalogue page. Moodle course candidates consume the existing client's list return type. Calendar acquisition, Planner/Register, registration execution, authentication and session ownership are unchanged.

## Source contracts

Academic uses two GET endpoints through the existing Neptun SessionAccess, on its existing worker:

- `RegisteredCourses/GetTerms`: dynamically discover labels and term values.
- `RegisteredCourses/GetRegisteredCourses`: pass the selected value unchanged as `request.termId`, with `sortAndPage.subjectName=asc`.

The deployed public Subjects module explicitly obtains terms through `getTermsWithActualTerm("RegisteredCourses/GetTerms")`, assigns the chosen `.value` to `termId`, and uses `RegisteredCourses/GetRegisteredCourses` without default paging. This confirms the module-specific term source; the catalogue's numeric term identifiers must not be assumed interchangeable. [Public Neptun Subjects module](https://neptunweb.semmelweis.hu/hallgato/chunk-XOEM3RGI.js).

The supplied correction prompt provides the same-session evidence for RegisteredCourses/Calendar subject and course ID equality. No authenticated account read was performed during this patch; the public frontend inspection required no login and did not access account data.

## Implementation

- `companion/registered_courses_api.py` validates status, origin/redirects, envelope, notifications and array data. It returns frozen registered-course metadata and fixed diagnostic codes, closes responses and sanitizes errors. HTTP 401/403, network/timeout, malformed data and server rejection are failures, not successful empty inventories.
- `academic/sources.py` groups rows by `subjectId`. Identical rows collapse. Lecture/practical rows become one subject with separate course metadata. Missing timetable text and missing Calendar occurrences do not remove subjects. No catalogue, curriculum, `isRegistered` or page-0–50 filter remains in Academic.
- Conflicting subject names produce an explicit conflict label; conflicting subject codes are left blank. Conflicting course variants are retained as metadata with a partial diagnostic instead of choosing arbitrarily. Invalid required identities are excluded with partial coverage. No dates are synthesized from timetable text.
- `academic/models.py` preserves subject code and typed registered-course metadata. Classes still use CalendarReader and exact subject ID joins; the Calendar reader itself was not changed.
- `companion/moodle_controller.py` iterates the list returned by `MoodleClient.list_courses()` directly. The Moodle client and authentication flow were not changed.
- Existing binding storage is not migrated or rewritten by discovery. Matching IDs retain bindings. Unmatched IDs remain stored and are marked unavailable in current service metadata after a complete inventory, or unverified after a partial inventory. The subject pane reports that these bindings were preserved. No name-based replacement or automatic binding occurs.
- `academic_check.py` now uses list-valued Moodle fixtures and includes an integration check with the real MoodleClient/parser over synthetic HTML, preventing the original dictionary-fixture bug from recurring.

The UI keeps its existing layout. Its previous bounded-catalogue warning is replaced with actual registered-inventory status, conflict/partial warnings or a valid empty state. Independent Classes and Tasks failure handling remains intact.

## Validation

All **549 offline checks passed**:

- RegisteredCourses: 28; Academic: 56.
- Calendar: 58; SubjectApi: 18; Planner: 37; Register/executor: 45; presets: 50.
- Moodle assignments: 16; Moodle backend authentication: 12; imported Moodle acquisition suite: 152.
- Login integration: 7; synchronized login: 11; startup authentication: 5; keepalive: 16.
- UI smoke: 6; Moodle parallel browser/authentication: 26; three-surface shell/isolation: 6.

The browser fixture tests initially could not load their local HTTP pages inside the filesystem/network sandbox. Both passed when rerun outside the sandbox against their local fixtures. No test used account credentials or invoked a registration write. Only explicit offline check scripts were run, not broad legacy discovery.

Focused coverage includes a 72-subject inventory without the old page limit, lecture/practical grouping, no-event subjects, direct Calendar identity joins, no timetable synthesis, complete-empty versus failed reads, metadata conflicts, stale asynchronous results, list-valued Moodle discovery, preservation of pre-existing binding bytes, unmatched binding retention and independent source failures.

Compilation passed for the changed application modules and checks.

## Manual acceptance — pending normal sign-in

1. Sign in normally and open Copilot → Academic.
2. Select the current term and compare the subject list with Neptun Registered Courses.
3. Verify subjects with multiple registered courses appear once and subjects with no current-week event remain listed.
4. Compare Classes with Neptun Calendar for the same week; select a no-event subject and verify the explicit empty-window state.
5. Verify Moodle candidates load. Confirm a correct binding and compare Tasks with the existing assignment reader.
6. Restart and verify the binding is restored. Unmatched previous bindings must be preserved rather than deleted or remapped.
7. Verify Planner/Register retain their current behavior and source failures stay confined to the affected Academic section.
8. Confirm no registration, calendar-edit or task-write endpoint was called.

This patch stops at registered subjects, actual classes and Moodle tasks.
