# Coordinated Moodle browser and backend login

## SeKA compatibility update — 2026-10-28

SeKA now serves `/simplesaml/module.php/core/loginuserpass` and carries
`AuthState` in the login form action query, without a hidden state input. Both
Moodle flows accept this form and the older `.php`/hidden-input form. The backend
validates the response and form action against the exact SeKA origin and these
two paths, then posts to the supplied action without rebuilding its query.
The browser leaves query submission to the website. Missing, empty, duplicate,
or conflicting state is rejected before credential submission; existing browser
challenge, form, origin, and one-submission checks remain in place.

Live validation reached `connected` in both the actual embedded WebEngine
coordinator and backend coordinator, including backend course-access verification.
No credentials or session values were printed or persisted by the validation.
Offline validation passed 29 parallel-browser checks, 14 backend-auth checks,
157 package tests, and 5 startup checks. Five shell checks passed; the provenance
check reports a pre-existing `kaltura.py` checksum mismatch, outside this change.
The older validation notes below describe previous versions.

Application startup starts Moodle browser and backend authentication alongside
Neptun browser and API-agent preparation. Moodle's two independent flows use one
transient snapshot from the same Neptun username/password source. No initial
**Connect Moodle** action is required. Neptun remains the startup surface and retains its
existing login, session, Copilot gate and keepalive behavior. No live university
login was performed during implementation.

## Controls and outcomes

Launch the app normally. All four flows start without waiting for one another's
authentication result. Moodle uses the existing `NEPTUN_USERNAME` /
`NEPTUN_PASSWORD` configuration loader on its own worker; separate `MOODLE_*`
settings are not needed or used by the host. No `.env` contents are read by
development checks or copied, rewritten, or logged. The credential source remains
injectable for future UI input. The imported standalone Moodle package retains
its original no-argument configuration behavior.

Neptun's TOTP barrier and Copilot access gate are unchanged. Moodle success does
not unlock Copilot, and Moodle failure cannot block Neptun's successful login.
Neptun retry and Moodle retry remain separate; retrying one does not reset the other.

The surface shows separate **Browser** and **Backend** states. The permanent host
indicator says **Moodle: connected** only when both have independently verified
authentication. Either can succeed while the other fails. A failed side does
not reset the successful side or affect Neptun.

**Connect Moodle** can retry once the current operations finish. It preserves a
successful backend session, and checks an existing authenticated browser before
starting any new browser login. Every attempt retains the exact same browser,
page and profile. Duplicate connect actions are ignored while busy.

**Cancel** ends browser automation/observation, drops pending credentials, and
cancels an in-progress backend result. It preserves an already verified backend.
It cannot recall browser requests already submitted. **Disconnect Moodle backend**
keeps its existing backend-only behavior. Browser logout uses Moodle's own UI;
the host never issues shared SSO logout or copies session material.

## Ownership and verification

- `MoodleConnectCoordinator` owns the credential-loading worker and coordinates
  the two operations. Its signals contain only immutable, sanitized states.
- `MoodleSessionController` retains exclusive ownership of its Requests client
  and worker. It has no browser reference. `MoodleClient.connect(credentials=...)`
  uses the supplied SAML flow, then `list_courses()` verifies authenticated
  read access. Nominal login or cookie receipt alone is insufficient.
- `MoodleBrowserLoginCoordinator` observes only the existing Moodle page. It has
  no Requests client or Neptun controller reference. A same-origin Moodle logout
  marker, with no password/SAML form or security challenge, verifies browser
  success. Only small state enums cross from JavaScript to Python.

The two imported interface changes are recorded separately from original source
hashes in `moodle_acquisition/HOST_PATCH_SHA256.json`. `auth.login()` and
`MoodleClient.connect()` still support no-argument callers. The SAML request
sequence is unchanged; the other 12 imported modules remain byte-for-byte intact.

## Browser boundary

The browser navigates normally through
`https://itc.semmelweis.hu/moodle/auth/shibboleth/index.php`. Automatic credential
submission is restricted to HTTPS `seka.semmelweis.hu` and the exact path
`/simplesaml/module.php/core/loginuserpass.php`.

A credential-free probe checks the expected visible username/password inputs,
hidden AuthState, shared POST form, allowed action, and absence of extra controls
or recognized challenge markers. SeKA's normal `input type="image"` Login control
is accepted alongside standard submit buttons. An isolated-world permit binds the subsequent
submission to those exact DOM elements. The submission script rechecks origin,
path and form immediately before filling; it clears the fields and stops if the
browser changes the supplied values or the form no longer matches. Values are
JSON-encoded, never printed. Only one automatic submission is allowed per attempt.

The website carries and submits its own AuthState, SAMLResponse and RelayState.
The host does not extract or transfer those values. No cookies, storage, tokens,
sesskeys, authenticated HTML or session objects cross between contexts. Moodle
Requests, Moodle WebEngine, Neptun Requests and Neptun WebEngine stay independent.

An unexpected origin/path/form, CAPTCHA/MFA marker, or timeout requests manual
action and drops the credential snapshot. The host status indicator reports the
manual step without switching surfaces or hiding Neptun's TOTP entry. The user
can open Moodle to complete the step; its browser remains on the challenge page.
The observer may subsequently verify manual completion but never retries a
credential submission automatically. Unrecognized live-site changes may therefore
require manual login. No Playwright or challenge bypass is used.

Attempt, navigation and JavaScript request generations reject stale callbacks.
Probes wait for navigation to finish, since Chromium can expose the old submitted
form while waiting for an identity-provider response. This avoids a false manual
handoff without submitting credentials again.
Browser automation has a 60-second deadline; passive verification after manual
handoff may continue until cancel/close. Shutdown invalidates browser callbacks,
drops credentials and drains workers while Qt continues processing events.
The existing backend's 60-second per-request timeout and cooperative cancellation
remain unchanged. Python/Qt cannot guarantee physical memory erasure; the host
drops references once each operation no longer needs the snapshot.

## Offline validation

For the SeKA image-button/focus fix, **210 checks passed**: 26 Moodle parallel
fixtures, 12 backend checks, 110 imported package tests, 6 shell checks, 4 startup
checks, 4 UI checks, 11 synchronized-login checks, 12 Neptun browser-login checks,
16 keepalive checks and 9 browser-keepalive checks. Compilation passed. No live
credential submission was performed for this fix.

The preceding automatic-startup version passed **278 checks**: 24 parallel-login fixtures,
4 startup/source checks, 12 existing Moodle backend checks, 110 imported package
tests, 6 shell checks, and 122 Neptun regression checks. `compileall` passed.
WebEngine printed GPU fallback diagnostics
but all browser checks completed successfully. Live university authentication
remains untested in this patch.

Run the explicit scripts with the project virtual environment; do not discover
legacy live `test_*.py` files. Browser tests require QtWebEngine/local-server
permissions and block external requests. Backend tests use synthetic HTTP and
credentials; no live authentication is attempted.

```powershell
.\.venv\Scripts\python.exe moodle_parallel_check.py
.\.venv\Scripts\python.exe startup_auth_check.py
.\.venv\Scripts\python.exe moodle_auth_check.py
.\.venv\Scripts\python.exe moodle_package_check.py
.\.venv\Scripts\python.exe moodle_shell_check.py
.\.venv\Scripts\python.exe -m compileall -q companion moodle_acquisition moodle_acquisition_tests neptun_app.py moodle_parallel_check.py startup_auth_check.py moodle_auth_check.py moodle_shell_check.py moodle_package_check.py
```

The parallel fixtures exercise the real WebEngine redirect/form/SAML-return
sequence and imported backend flow; independent successes/failures; previously
authenticated browser reuse; origin/path/form/action rejection; a form changed
between probe and submission; CAPTCHA/MFA/manual completion; exact special-character
credential handling and input-normalization rejection; stale callbacks; persistent
view/page/profile identities; independent cookie stores and Neptun gating;
credential-loading failure/cancel; timeout; and window/application shutdown.
The startup fixture additionally starts all four flows without clicking Moodle,
verifies the unchanged Neptun TOTP barrier, and confirms a later Moodle failure
does not undo Copilot access. Four lightweight startup checks verify production
timer wiring, use of Neptun credentials despite differing obsolete Moodle
settings, operation without Moodle settings, and no fallback to a different
account when Neptun credentials are missing.
A delayed identity-provider response fixture verifies that the pending navigation
neither triggers another submission nor incorrectly requests manual action.
The SeKA button fix adds fixtures for successful image-button login and an MFA
challenge on that form while Neptun's TOTP entry is visible. The latter verifies
that Moodle does not take over the surface, and manual completion still works.

Also rerun `ui_smoke_check.py`, `synced_login_check.py`,
`login_integration_check.py`, `subject_lookup_check.py`, `planning_check.py`,
`keepalive_check.py`, `keepalive_diagnostic_check.py`, `sleep_inhibitor_check.py`,
`browser_login_check.py`, and `browser_keepalive_check.py` individually.

## Manual live acceptance — user initiated only

1. Launch `.\.venv\Scripts\python.exe neptun_app.py` from the project directory.
2. Confirm Neptun remains the initial surface and its usual login preparation starts.
   Moodle authentication should also start automatically; do not click Connect Moodle.
3. Open **Moodle** to inspect the separate **Browser** and **Backend** indicators.
   Both should be progressing or already connected using your Neptun credentials.
4. Return to **Neptun**, complete its usual TOTP step and confirm Copilot access
   and existing keepalive controls behave as before, independently of Moodle.
5. Confirm Moodle backend status progresses through signing in/verifying while
   the UI remains responsive. Neither side waits for Neptun TOTP to begin login.
6. Watch the embedded browser enter its normal Shibboleth flow. Credentials should
   be filled only on the recognized Semmelweis username/password form. An already
   authenticated browser should be reused without another submission.
7. With no challenge, confirm both component states become connected and the host
   indicator says **Moodle: connected**. Backend success alone must not produce
   that combined status.
8. Switch repeatedly between **Neptun**, **Moodle**, and **Copilot**. Confirm both
   browser sessions and page state persist, with no surface-switch reload.
9. If a real CAPTCHA/MFA/unrecognized security step appears, confirm the browser
   stops automatic submission and shows **manual action required**. Complete the
   legitimate flow manually; confirm browser verification then updates. Do not
   bypass the challenge. If none occurs, this live branch remains untested.

Optional cleanup check: disconnect the Moodle backend and confirm Moodle browser
and Neptun remain signed in; reconnect to verify browser reuse. Close the app
during a pending Moodle connection and confirm it drains without a QThread crash.

Task/deadline extraction, mapping, cross-system features, Kaltura and registration
execution remain outside this patch.
