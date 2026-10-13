# Independent Moodle backend authentication

## Use

This document records the backend-only milestone. The host now starts both Moodle
logins automatically alongside Neptun using the Neptun credential source;
**Connect Moodle** remains a retry/reconnect action. See [parallel authentication](MOODLE_PARALLEL_AUTH.md)
for current controls and manual acceptance steps. Backend ownership, verification
and isolation described below remain in place. The imported `auth.py`/`client.py`
now accept an optional transient credential snapshot without changing the SAML
request sequence; all other supplied source files remain unchanged.

Launch `neptun_app.py` as before. Neptun remains the startup surface with its
existing authentication and Copilot gate. Open **Moodle** and press **Connect
Moodle backend** to start a separate backend login. The imported flow reads
`MOODLE_USERNAME` and `MOODLE_PASSWORD` from its existing environment/dotenv
configuration. This patch does not read, modify or copy credential files during
development or tests. No backend login runs automatically at startup.

Backend status is visible on the Moodle surface and in the host's permanent
status indicator, independently of the existing Neptun/browser/API indicators.
Either backend can be connected while the other is disconnected. Moodle success
does not enable Neptun's gated Copilot workspace, and Moodle failure does not
reset Neptun or stop its keepalive.

Sign in to the embedded Moodle website interactively through its normal
Shibboleth flow. Backend connection is not evidence of browser authentication.
The backend controls do not navigate the browser, inject scripts, or change its
page, profile or authentication data. Use Moodle's own browser UI for browser
logout; **Disconnect Moodle backend** closes only the private backend session.
It does not submit a shared SSO logout request.

## Ownership, verification and privacy

`neptun_app.py` owns a `MoodleSessionController` as a child of the application,
separate from `SessionController`. It has no Neptun controller/session or browser
reference. Its QThread worker calls the unchanged imported
`MoodleClient.connect()`, which uses `moodle_acquisition.auth.login()` and creates
its own `requests.Session`. No SAML protocol is reimplemented in the host.

After that flow returns, the worker invokes the existing `list_courses()` read.
That client validates authenticated HTML and discovers course links, with the
existing dashboard-to-home fallback. Only successful discovery changes backend
state to connected. Verification failure closes the newly returned client.
The imported client treats empty/unrecognized course discovery as an error;
such an account is therefore left unverified even if login itself succeeded.
Discovery is used only for verification: no course data or authenticated HTML
is sent to the UI, mapped to Neptun, or stored by this milestone.

UI signals contain only an immutable phase/busy state. Messages are fixed host
strings; raw exceptions and cleanup errors are discarded. There are no credential,
AuthState, SAMLResponse, RelayState, sesskey, cookie, token, session or HTML signal
payloads/log messages. No authentication material moves between Requests and
WebEngine, between the two browser profiles, or between Neptun and Moodle.

## Lifecycle

Only one Moodle login worker can run at a time. A new idle login closes any
previous backend client. Reset/logout increments a generation and cancels the
pending result, immediately reporting disconnected. A client returning from a
cancelled or obsolete worker is closed, never installed in the controller.
Failed re-login cannot retain the previous connected session.

Cancellation is cooperative: it cannot interrupt the imported synchronous SAML
flow mid-request. That existing flow retains its 60-second per-request timeout;
it may finish its login sequence before cancellation can dispose the result.
Verification is skipped if cancellation is seen before it begins. Retry remains
disabled until the worker exits. No automatic retry or security-control bypass
is implemented.

Closing the window during a Moodle operation stops Neptun keepalive through its
existing close method, marks Moodle closed and defers window destruction until
Moodle cleanup finishes. Qt continues processing events. Explicit application
quit drains the remaining Moodle worker with a Qt event loop after the existing
Neptun shutdown callback; it does not destroy a running QThread. Browser pages
are still destroyed before their profiles.

## Changes and validation

Added `companion/moodle_controller.py`, `moodle_auth_check.py`, the four unchanged
imported suites in `moodle_acquisition_tests/`, and `moodle_package_check.py`.
Updated host wiring in `neptun_app.py`/`companion/window.py`, backend controls in
`companion/moodle_view.py`, requirements and documentation. The imported package,
Neptun authentication/session code, keepalive implementation, Planner and Register
were not changed. Beautiful Soup was added to the project virtual environment
and requirements as the imported package's existing parser dependency.

On 2026-09-21, **250 explicit offline/synthetic checks passed**:

| Group | Passed |
| --- | ---: |
| Moodle host authentication (`moodle_auth_check.py`) | 12 |
| Imported Moodle suites (`moodle_package_check.py`) | 110 |
| Existing Moodle shell checks | 6 |
| Existing Neptun UI, synchronized login, API login, catalogue, planner, keepalive, diagnostics, power and browser suites | 122 |

New fixtures run the actual imported SAML/client code with synthetic HTTP,
credentials and course HTML. They verify success transitions, verification
failure, empty discovery, failure isolation, fresh session ownership on retry,
late-result cancellation, logout, asynchronous window/app shutdown, all four
connection combinations, browser identity preservation and sanitized signals/UI
and logs. The shell checks continue to prove same-origin cookie/storage isolation.
Imported tests run with live Python sockets and real dotenv reads blocked.
Compilation passed for the changed host, imported code and checks.

```powershell
.\.venv\Scripts\python.exe moodle_auth_check.py
.\.venv\Scripts\python.exe moodle_package_check.py
.\.venv\Scripts\python.exe moodle_shell_check.py
.\.venv\Scripts\python.exe -m compileall -q companion moodle_acquisition moodle_acquisition_tests neptun_app.py moodle_auth_check.py moodle_package_check.py
```

Existing scripts rerun individually: `ui_smoke_check.py`, `synced_login_check.py`,
`login_integration_check.py`, `subject_lookup_check.py`, `planning_check.py`,
`keepalive_check.py`, `keepalive_diagnostic_check.py`, `sleep_inhibitor_check.py`,
`browser_login_check.py`, and `browser_keepalive_check.py`. WebEngine tests use
loopback fixtures. Broad discovery of legacy live `test_*.py` files was not used.

No live Moodle authentication was performed. Interactive/security challenges and
real-site changes remain subject to live validation. Task/deadline extraction,
course mapping, cross-system features and registration execution remain out of
scope.
