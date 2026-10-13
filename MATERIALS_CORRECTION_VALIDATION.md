# Materials disambiguation correction — validation

Implemented and validated on 2026-09-29 against the requested correction brief.

## Changes

- Discovery resolves wrappers and enriches dates before assigning narrow lecture-container dates and filtering by the selected date. Out-of-week slides now date their own recordings before both are excluded. The component reducer is unchanged.
- Dated Chemistry labels retain their existing matching behavior. Numbered lecture containers require actual date evidence; lecture number is not equated to semester week. Broad sections and folders never inherit a sibling's date. Full conflicting dates remain manual.
- Materials reuses the acquisition package's explicit-course-year filename enrichment. Source course year, source course ID and bound enrolled course ID remain separate. Numeric path IDs, month-only strings and year-only recording labels do not become teaching dates.
- A visible lecture URL module may establish an explicit linked-source edge to a same-origin folder/resource module. Destination course identity, exact module membership and ancestor visibility are verified through bounded reads. Other destination activities are not crawled; original bindings remain unchanged. At most four edges share the existing Search request/time budget.
- Candidates retain safe terminal filename, child module/source identities, source-edge provenance, full date evidence and direct/inherited association. Acquisition URLs remain private to the Moodle owner.
- `MaterialTarget` retains occurrence start/end, course ID/code/type, date and same-day count. Filename times and A/B groups are not automatically mapped.
- Registered-subject loading now triggers `Calendar/GetExportTermInterval` through the existing Neptun session. Successful bounds populate date selectors automatically, with `export_term_interval` provenance and no unsupported Week N labels. Cache keys include authentication generation, term and active training. Logout/cancellation invalidates the reader. A saved user-confirmed range is only an explicitly labeled failure fallback.
- The manual date-entry dialog was replaced with **Load date ranges**. Cross-year rows display both years. Search remains metadata-only; acquisition still requires **Retrieve selected**.

No Planner, Register, authentication, keepalive, session ownership, Kaltura or FFmpeg implementation was changed. No imported acquisition files or their provenance hashes were changed.

## Offline checks

| Run | Result |
| --- | --- |
| `python -m unittest materials_disambiguation_check materials_check binding_matching_check -q` | 152 checks passed, with the existing sandbox-inaccessible FFmpeg check skipped. Includes 37 new correction checks. |
| `python -m unittest materials_check.AcquisitionChecks -q` outside the sandbox | All 12 passed, including synthetic local FFmpeg segmentation; no lecture media used. |
| CalendarReader, RegisteredCourses, Academic, Moodle auth/assignments, Planner, Register, presets, keepalive and UI smoke suites | All 324 passed. |
| `python moodle_package_check.py` | All 152 imported parser/resolver/acquisition/Kaltura/assignment fixture tests passed. Live network and credential loading blocked. |
| Browser/session suites: Moodle shell, parallel/startup auth, synchronized login, browser keepalive, subject lookup | 74 of 75 passed in the combined invocation. One shell assertion requires a fresh process with no preloaded auth modules; standalone `python moodle_shell_check.py` then passed all 6 shell checks. No shell code/test changes were made for that invocation issue. |
| `compileall` for Materials, the changed view and checks | Passed. |

The existing out-of-week fixture was updated to permit necessary metadata wrapper resolution while still forbidding media reads. New fixtures cover both Biophysics target dates, Chemistry, conflicts, broad-container isolation, short filenames and numeric IDs, validated/hidden/unrelated linked destinations, source-year separation, same-day ambiguity, occurrence retention, interval parsing/cache/cancellation, automatic UI population and labeled fallback.

## Live read-only checks

[Sanitized live results](debug/materials_fix_live.json) were produced through normal authentication and the existing controllers. No media was downloaded, no binding was changed, and no registration or Moodle write operation was invoked.

| Target | Slides | Recording | Evidence |
| --- | --- | --- | --- |
| Chemistry, September 24 | Found | Found | Correct dated label; 3 metadata requests. |
| Biophysics, September 22 | Found | Found | Exactly the correct slide and recording remain; recording inherits September 22 from its own lecture container. |
| Biophysics, September 15 | Found | Found | Reused `2024 recording` remains valid in the September 15 teaching container. |
| Anatomy, September 7 | Ambiguous | Ambiguous | Explicit link from course 13030/module 19474 validates course 13326/folder 19771. Folder candidates are available; short recording filenames have September 7 dates. A/B and multiple same-day alternatives remain manual. |

The actual Materials service and view loaded the selected term `2026/27/1`, fetched browsing bounds **September 1, 2026–January 31, 2027**, and populated **22 date ranges plus Undated / topic materials**. All six bounded Calendar coverage windows completed. No manual dates were entered. The later cross-year label clarification was verified offline; it does not change the fetched dates.

The temporary validation harness initially mistook the startup disconnected state for completion. Its gating was corrected, the normal sign-in window was reopened, and the full live range/service/UI validation then completed successfully. The temporary harness was removed after validation.

## Remaining intentional limits

- Anatomy still requires explicit selection where date-only evidence cannot distinguish subgroup or same-day lecture slots. Undated slides are not assigned by filename ordering.
- Unknown or unsupported linked destinations remain unresolved; the adapter does not bypass global course boundaries or crawl repositories generally.
- Export bounds are browsing bounds, not official teaching-period dates. Previously saved teaching ranges retain their original provenance when used as a fallback.
- Calendar export queries use a date point derived from the chosen academic half because the verified endpoint accepts dates, not term/training GUID parameters. Returned bounds are validated; the query point is never substituted for a failed server result.
