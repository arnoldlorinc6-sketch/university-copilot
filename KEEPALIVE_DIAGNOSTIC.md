# Dual-session Calendar keepalive diagnostic

The current report is `debug/keepalive_diagnostic.json`. Each user-started run
replaces it with a JSON array containing one entry per attempt. Entries are
written immediately, updated as each context finishes, and retained on Stop.
Writes use atomic sibling-file replacement; offline tests use temporary paths.

Each context records `refresh_http_status`, `new_token_received`,
`session_timeout_minutes`, **`calendar_activity_http_status`**, `ok`, and
`error_category`. Browser entries additionally record
`browser_token_storage_updated`. The outer entry contains `elapsed_seconds`,
`api_agent`, `embedded_browser`, and `overall_ok`.

`calendar_activity_http_status` replaces the old `probe_http_status`: it now
specifically measures GET `Calendar/GetNewAllAppointmentInvitations` after
refresh. Old reports with `probe_http_status` measured Terms and must not be
interpreted as Calendar evidence. Historical reports are retained; the live
launcher archives existing reports with `_before_calendar_YYYYMMDD_HHMMSS` names
before starting the application.

No credentials, bearer values, cookies, headers, IDs, URLs, response bodies or
exception text are persisted. Browser Calendar JSON is consumed and discarded
within the page. Browser results are allowlisted before crossing Qt and rebuilt
against the Python schema before writing. The API Calendar body is closed
without parsing or retaining it. The API worker uses its own locked session.

`overall_ok` requires independent success in both contexts. A successful refresh
without successful Calendar activity does not count. Pending work becomes
`cancelled` on Stop, rather than being treated as a server rejection. A failure
in one context can cancel the other. Results arriving after cancellation cannot
restart the run or overwrite a later report.

`elapsed_seconds` is the last update time of an attempt, relative to Start. Local
browser logout observation between attempts stops the run without inventing an
HTTP failure or rewriting a previously successful attempt.

The optional `debug/keepalive_acceptance.json` adds timestamps, counters, running
and browser-availability flags, and sleep-request state for the 27-minute live
test. It does not collect page contents. See
[KEEPALIVE_TESTS.md](KEEPALIVE_TESTS.md) for procedure and limitations.

## Validation on 2026-09-19

- 24 coordinator, API instrumentation/privacy and injected power-wrapper checks
  passed.
- 9 QtWebEngine loopback checks passed outside the sandbox. The sandboxed
  browser attempt could not initialize the fixture and was stopped.
- 77 existing catalogue, login, synchronized-login, UI and planner checks passed;
  110 checks passed in total. Compilation passed.
- The 27-minute live run completed with six independently successful cycles in
  each context. Stop released the Windows sleep request. A further 310.83 seconds
  of observation confirmed no further keepalive work. Manual browser-usability
  and physical display-off confirmation remain pending; full acceptance is not
  claimed for those unverified portions.

### Live request evidence

On 2026-09-19, the user started keepalive after normal dual login at approximately
13:54:51 UTC. No automated navigation, clicks or input were performed during the
run. Both contexts independently returned the following statuses:

| Elapsed seconds | API refresh | API Calendar | Browser refresh | Browser Calendar |
| ---: | ---: | ---: | ---: | ---: |
| 1.41 | 200 | 200 | 200 | 200 |
| 302.47 | 200 | 200 | 200 | 200 |
| 602.83 | 200 | 200 | 200 | 200 |
| 902.19 | 200 | 200 | 200 | 200 |
| 1202.84 | 200 | 200 | 200 | 200 |
| 1502.30 | 200 | 200 | 200 | 200 |

The browser confirmed its local token replacement on every cycle. There were
six attempts, six API successes, six browser successes and zero failed cycles.
The application observed no browser logout during the run. Windows accepted the
system-only sleep request; it remained active during the run. At 14:21:51 UTC
(1620.03 seconds elapsed), Stop released it successfully, with no request worker
pending from the completed cycles.

At 14:27:02 UTC (1930.86 seconds elapsed), the acceptance monitor recorded
`no_further_keepalive_work`: six attempts remained, no API worker or browser job
was active, sleep prevention remained released, and the browser was still
observed authenticated. This covers the next nominal five-minute cycle boundary.
Keepalive was left stopped. The app's Return to Neptun control was invoked after
the active run; known frontend navigation controls were not exposed by the
available accessibility query, so ordinary frontend navigation was not verified.

This separately demonstrates authenticated API Calendar access through minute
25, rather than inferring API health from browser success. It does not establish
the API's exact inactivity timeout or prove which of the two requests extends
that session. Physical display-off and ordinary frontend navigation require
user confirmation; the diagnostic does not capture the screen or page contents.

The old three-minute Terms procedure and temporary-removal instructions have
been replaced. Diagnostics remain part of the keepalive success verification;
removing the Calendar activity would remove the mechanism being tested.

## Changed files

- `companion/keepalive.py`: five-minute monotonic scheduling, API Calendar
  activity, verified dual-cycle counting, scoped sleep-request lifecycle.
- `companion/browser_keepalive.py`: page-local refresh, token update and Calendar
  sequence; local JSON consumption; allowlisted metadata before crossing Qt.
- `companion/keepalive_diagnostic.py`: explicit Calendar status schema and
  Calendar failure category.
- `companion/sleep_inhibitor.py`: small Windows-only idle-sleep wrapper with
  nonfatal status and explicit release.
- `neptun_session.py`: reject refresh redirects, validate token response shape,
  and remove raw response text from refresh errors.
- `keepalive_check.py`, `keepalive_diagnostic_check.py`,
  `browser_keepalive_check.py`, `sleep_inhibitor_check.py`: focused verification.
- `keepalive_live_check.py`: opt-in acceptance launcher using normal login and
  user-started keepalive; separate sanitized observation report.
- `README.md`, `KEEPALIVE_TESTS.md`, `KEEPALIVE_DIAGNOSTIC.md`: current procedure,
  schema, limitations and evidence. Historical diagnostic JSON is retained.

Planner, Register and login-flow implementation are unchanged.

