# Moodle shell milestone

This records the completed first milestone. The subsequent independent backend
authentication milestone is documented in [MOODLE_AUTHENTICATION.md](MOODLE_AUTHENTICATION.md).
Its controller now invokes the supplied package; the shell persistence/isolation
described here remains unchanged.

## Host inspection and scope

Before this patch, `companion/window.py` owned a two-widget stack: the persistent
`NeptunBrowser` and the native Copilot workspace. `neptun_app.py` attached the
Neptun login and keepalive services directly to the Neptun page. Neptun's explicit
login reset owns profile replacement; ordinary workspace navigation did not.
The existing Copilot button was enabled only after successful dual login.

The patch extends that stack to Neptun / Moodle / Copilot. Shared navigation
buttons remain visible on all three surfaces. Neptun is selected on startup.
Moodle can be opened independently; Copilot retains its existing Neptun login
gate. Existing Copilot and Return to Neptun buttons still work and update the
shared navigation's selected state.

Switching calls only `QStackedWidget.setCurrentWidget`. Both browser views,
their pages and profiles, and the Copilot workspace are created once. Switching
does not navigate, reload, replace pages or recreate profiles. Browser route,
history, form content, scroll position and unsent Copilot input survive switching.

`companion/moodle_view.py` loads the supplied package's Moodle site root in an
independent unnamed `QWebEngineProfile`. Persistence means the application
lifetime, not disk-backed credentials across restarts. The profile is
off-the-record, distinct from both Neptun and the Qt default profile. No cookies,
tokens, local storage or Requests sessions are transferred. Each page is deleted
before its profile on shutdown. Retry reloads Moodle only on explicit action.

The 14 Python files in `moodle_acquisition` were copied unchanged from the
user-confirmed extracted directory because the supplied ZIP path was missing.
See its `UPSTREAM.md` and hash manifest. The shell does not import or invoke
the package's existing authentication/acquisition code. No Moodle login service,
credential access, SAML automation, session export, acquisition controls or
Neptun-to-Moodle authentication bridge is introduced.

Planner, Register, Neptun browser/authentication, keepalive and session-access
implementations were not changed. The shell's existing login-completion callback
also sets the new Copilot navigation button's enabled state.

## Changed files

- `companion/window.py`: shared navigation, third surface, Moodle shutdown.
- `companion/moodle_view.py`: independent Moodle browser presentation/lifecycle.
- `moodle_acquisition/`: unmodified supplied source plus provenance/hash manifest.
- `moodle_shell_check.py`: six synthetic shell/isolation checks.
- `ui_smoke_check.py`: account for two initial browser loads and locate Copilot
  by widget identity instead of its old stack index.
- `README.md`, `MOODLE_SHELL.md`: scope and validation documentation.

## Validation on 2026-09-21

All **128 explicit offline/synthetic checks passed**, plus compilation:

| Check script | Passed |
| --- | ---: |
| moodle_shell_check.py | 6 |
| ui_smoke_check.py | 4 |
| synced_login_check.py | 11 |
| login_integration_check.py | 7 |
| subject_lookup_check.py | 18 |
| planning_check.py | 37 |
| keepalive_check.py | 16 |
| keepalive_diagnostic_check.py | 5 |
| sleep_inhibitor_check.py | 3 |
| browser_login_check.py | 12 |
| browser_keepalive_check.py | 9 |

The shell checks intercept initial production loads, block external browser
requests, and use only a loopback server. Both browsers deliberately visit the
same origin, proving isolation comes from separate profiles rather than from
different domains. They check cookies, local/session storage, all six navigation
directions, the existing login gate, view/page/profile identity, DOM state,
history, scroll position, workspace state, Neptun-reset isolation, error fallback,
page-before-profile destruction and unmodified acquisition sources. Host
construction is checked with credential loading and Requests-session creation
forbidden. No live authentication was performed.

Run individual scripts using `.\.venv\Scripts\python.exe <script>`.
QtWebEngine fixture tests require local Chromium/loopback permissions.
Compilation command:

```powershell
.\.venv\Scripts\python.exe -m compileall -q companion moodle_acquisition neptun_app.py moodle_shell_check.py ui_smoke_check.py
```

Do not use broad discovery of the legacy `test_*.py` scripts: some make live
requests. Live Moodle login and acquisition integration remain later milestones.
