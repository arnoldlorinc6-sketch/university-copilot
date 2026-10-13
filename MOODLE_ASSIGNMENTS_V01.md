# Moodle assignment reader v0.1

Implemented 2026-09-27 against `MOODLE_TASK_EXTRACTION_RESEARCH.md`. Offline validation is complete. No live Moodle extraction was run for this implementation milestone.

## What is available

Right-click the existing **Moodle** navigation button and choose **Inspect Moodle assignments (read only)**, or press **Ctrl+Shift+M**. This opens a small inspection dialog without changing the three-surface layout or navigating either browser.

Enter one to five Moodle **course names**, separated by semicolons, and select **Read assignments**. For example: `Orvosi biofizika; Orvosi kémia`. Full names or unique partial names work; capitalization, accents, and repeated whitespace are ignored. Commas are retained as part of a course name. The backend must already be connected. Opening the dialog itself makes no requests; the reader creates no login and uses only the controller-owned Moodle client.

Names are matched against the authenticated course list off the UI thread. An exact name takes priority over partial matches. If a name matches multiple courses, choose the intended full title from the dropdown and click **Read selected courses**. If nothing matches, correct the name. No assignment pages are fetched until every name is resolved. Course IDs remain internal; identical titles show their IDs only to distinguish the choices. Editing names or signing out clears pending choices.

The result includes course/title/cmid, visibility, completion metadata, canonical activity URL, exact available calendar deadlines, local HTML date evidence, and sanitized diagnostics. It is plain text, not rendered authenticated HTML. No data is saved automatically.

## Extraction and limits

- Inventory comes from `core_courseformat_get_state`, accepting its observed JSON-string data or a validated direct object. Only `module == "assign"` identifies assignments. Localized `modname`, activity titles, completion, and feed membership do not control inventory.
- Both validated calendar feeds enrich the inventory. Only safely joined `assign` / `due` events with an explicit Unix `timestart` and the observed zero-duration shape supply exact due instants. URL/cmid, course association, and the inventory must agree. The reader does not assume `event.instance` is a cmid.
- Equal deadline candidates are one resolved instant; provenance retains the contributing sources. Disagreeing exact candidates remain unresolved, with a conflict diagnostic and an attempted authorized detail read.
- HTML enrichment uses the identified module's own activity-date block, followed by a targeted Tiles fragment and, when needed, an accessible assignment detail page. Wrapper/sibling dates are excluded. Restricted modules remain in inventory; their detail pages are not requested.
- English `Opened`, `Opens`, `Due` and Hungarian `Nyitva`, `Esedékes` are parsed deterministically. No title/lecture-date inference is used.
- Exact calendar timestamps use `zoneinfo` and the new declared `tzdata` dependency for Europe/Budapest, including DST.
- **Budapest is the user-specified timezone (2026-09-28).** Parsed HTML opening and due dates now populate the displayed fields using `Europe/Budapest`, including CET/CEST transitions. No server timezone verification is required. Provenance retains the local text value and records `user_specified_Europe/Budapest`. Calendar deadlines retain precedence; genuinely conflicting dates remain explicit.
- Up to five selected discovered courses, 1,000 state modules per course, 60 HTTP requests per operation, and a 180-second budget checked before each request. An already-running request retains the existing 60-second transport timeout. Cancel/logout stops subsequent requests and discards stale results after the in-flight request returns.
- The action feed requests at most 50 events per course. At that limit, `action_feed_limit` marks the read partial. Upcoming and action feeds are bounded views; omission is reported and never removes an assignment. No exhaustive historical-calendar claim is made.
- `complete` describes completion of the bounded read, not completeness of every deadline. Individual records can still have missing dates, restricted access, or conflicts. `partial`/`authentication_required` retain safely obtained inventory where available.

The new transport permits only the required exact HTTPS Moodle origin and paths, with read-method allowlisting. It disables automatic redirects and rejects redirects before following them. Expired authentication stops enrichment. Errors are fixed diagnostic codes; full server bodies, event descriptions, session objects, and authentication material never reach UI signals.

## Scope of code changes

| File | Change |
| --- | --- |
| `moodle_acquisition/assignments.py` | Frozen result/provenance models, structural inventory, calendar joining, semantic HTML parsing, bounded orchestration. |
| `moodle_acquisition/assignment_transport.py` | Strict authenticated read transport, envelope/ID/URL validation, cancellation/request/time limits, sanitized failures. |
| `moodle_acquisition/client.py` | Optional `read_ajax` hook reuses the existing Tiles payload through the stricter transport. Existing callers retain their behavior. |
| `companion/moodle_controller.py` | One serialized background assignment read, generation-aware cancellation, sanitized results, safe deferred disposal on reset/shutdown. |
| `companion/moodle_assignments_view.py`, `companion/window.py` | Explicit inspection dialog and context-menu/keyboard entry point. |
| `requirements.txt` | Explicit `tzdata` dependency. Installed in the project virtual environment for validation. |
| Tests and provenance manifests | New synthetic tests; explicit runner extended; original upstream hashes preserved and host additions tracked separately. |

Neptun authentication, keepalive, Planner, Register, registration execution, browser authentication, profile isolation, and lecture acquisition logic were not changed. No mapping, conversational assistant, submission-status inference, or broader task types were added.

## Offline validation

All final runs passed: **270 tests**, plus compilation of the changed packages/checks.

| Command (using `.venv\Scripts\python.exe`) | Tests |
| --- | ---: |
| `moodle_package_check.py` | 144, including 34 new extractor tests with additional parameterized cases |
| `moodle_assignments_check.py` | 11 new controller/lifecycle/UI tests |
| `moodle_auth_check.py` | 12 |
| `moodle_parallel_check.py` | 26 |
| `moodle_shell_check.py` | 6 |
| `startup_auth_check.py` | 5 |
| `synced_login_check.py` | 11 |
| `login_integration_check.py` | 7 |
| `keepalive_check.py` | 16 |
| `keepalive_diagnostic_check.py` | 5 |
| `browser_keepalive_check.py` | 9 |
| `browser_login_check.py` | 12 |
| `ui_smoke_check.py` | 6 |

Compile check:

```powershell
.\.venv\Scripts\python.exe -m compileall -q companion moodle_acquisition moodle_acquisition_tests moodle_assignments_check.py moodle_package_check.py moodle_shell_check.py
```

The browser fixtures required loopback access outside the sandbox. Their final runs passed despite Qt graphics-context warnings. The shell provenance assertion was updated to verify the explicitly added files and the changed Tiles hook; the upstream manifest was not rewritten. No broad legacy live-test discovery was used.

## Manual read-only validation — next step

1. Start the application normally and complete its existing login. Keep Moodle backend authentication connected. Open the inspection dialog with **Ctrl+Shift+M** or the Moodle button's context menu, then enter a course name (not its ID).
2. Read **one course at a time** for the first validation. The research sample used:

   | Format | Course ID | Research baseline, not a guaranteed current count |
   | --- | ---: | --- |
   | Topics: Mesterséges intelligencia, mint tanulási segédeszköz | 12828 | 5 assignments |
   | Tiles: Orvosi kémia | 12704 | 2 assignments despite no initial course-page assignment links |
   | Subsection-heavy: Orvosi biofizika I. | 13092 | 5 assignments, including 2 user-unavailable modules |

   Enter `Mesterséges intelligencia`, `Orvosi kémia`, or `Orvosi biofizika` for these examples, choosing the intended course if multiple names match. IDs in the table are reference information only.

3. Compare the returned IDs/titles/course association with the current structured course graph. If inspecting Moodle's browser network response locally, decode `core_courseformat_get_state` data if necessary and count unique modules with `module == "assign"`. Do not export or paste authenticated responses, cookies, or sesskeys. Changed course content can legitimately change the baseline counts.
4. For accessible assignments, compare the reader's exact `due_at` with Moodle's displayed **Due / Esedékes** date. The research example cmid 22715 had an expected-completion target on September 21 but an actual due date on October 4 at 23:59 Budapest time. The completion target must not replace the due date, regardless of the event's `overdue` flag. Recheck the current values rather than assume that old dates remain unchanged.
5. Check completed assignments and feed omissions: they must remain in inventory. The diagnostic source labels should distinguish omission from a failed feed. The reader must not report an empty successful inventory merely because the action feed is empty.
6. In Tiles, verify assignments appear even before expanding tiles in the browser. The reader should use the real database section ID for a needed fragment. Undated assignments must remain null; the research example cmid 3198 had no exposed date block.
7. In Biophysics, verify `visible=true, user_visible=false` entries remain identifiable and show `detail_read_skipped`. The synthetic request-trace tests prove no restricted detail traversal; a live validator should not open unavailable links to try to bypass that restriction.
8. Inspect opening evidence: explicit **Opened / Opens / Nyitva** values should appear in the opening field using Budapest time. HTML-only **Due / Esedékes** values should likewise appear when no accepted calendar deadline is available. October 5 uses `+02:00`; November 1 uses `+01:00`. No opening label means no inferred opening date.
9. Test **Cancel read** during a read, then retry. Cancel should preserve the backend session. If deliberately testing logout during a read, use the existing backend disconnect/reset path: results must clear, outstanding results must be discarded, and Neptun must remain unaffected. Login/reset should not overlap the draining worker.
10. Confirm the reader offers no write controls and makes only allowlisted read calls: ordinary authenticated page GETs, `core_courseformat_get_state`, the two calendar reads, and the verified Tiles fragment callback as needed. AJAX uses POST as a read transport; no completion toggles, submissions, event changes, or registration operations are part of this feature. Ordinary Moodle page access logging may still occur.

Stop after these checks. User/group deadline overrides and additional calendar paging remain separate follow-up work; this patch does not claim to resolve them.

## Course-name input follow-up

The name-matching change passed 177 targeted offline checks: 150 acquisition checks,
15 assignment controller/UI checks, and 12 existing backend-authentication checks.
Coverage includes exact/partial/accent-insensitive matching, commas in names,
multiple names resolving to one ID, duplicate-title ambiguity, unknown names,
explicit dropdown selection, and cancellation/reset during name discovery.
The earlier 270-test table records the initial v0.1 milestone; no live reads were
used for this follow-up.

## Budapest display follow-up

The user-specified timezone change passed 168 offline checks: 152 acquisition
checks and 16 assignment controller/UI checks. Coverage includes English and
Hungarian opening/due dates, HTML fallback after calendar rejection, rendered
opening/due fields, absent dates, conflicts, and the summer/winter offset change.
