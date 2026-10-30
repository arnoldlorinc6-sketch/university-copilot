# Copilot with embedded Neptun

Copilot is the desktop application. **Neptun** is the genuine embedded website.
The **API agent** is Copilot's independent requests/API session.

The shared navigation switches between **Neptun**, **Moodle**, and **Copilot**.
Neptun remains the startup surface; Copilot retains its normal dual-login gate.
Both browser instances and the workspace survive surface switches. Moodle has
its own isolated, in-memory browser profile. At startup, Moodle browser and backend
authentication begin alongside Neptun and its API agent, using the existing
`NEPTUN_USERNAME` and `NEPTUN_PASSWORD`. No separate Moodle credentials or initial
button click are needed. **Connect Moodle** remains available for retry/reconnect.
Only the recognized Semmelweis
login form is filled; challenges require manual completion. Each context verifies
its own success, and neither receives the other's session material. See
[parallel Moodle login and live validation](MOODLE_PARALLEL_AUTH.md),
[backend authentication](MOODLE_AUTHENTICATION.md), and [the shell milestone](MOODLE_SHELL.md).

```powershell
python -m pip install -r requirements.txt
python neptun_app.py
```

Materials recording downloads require Microsoft Edge and FFmpeg/FFprobe. The
desktop requirements include Playwright, which automates the existing Edge
installation; no separate Playwright browser download is needed. Existing local
development AI connections remain usable for lecture notes without running the
optional backend. Explicit backend transcription selection takes priority and
does not fall back to local API calls. Pilot/production builds require backend
transcription.

For a reproducible development/test installation, use `requirements-dev.txt`.
See [the Phase 5A baseline](docs/PHASE5A_BASELINE.md) for backend environment
loading, external tools, credit/replay expectations, and offline regression commands.
Phase 5B adds [opt-in backend structured reasoning](docs/ai_architecture_audit/18_phase5b_backend_reasoning.md)
without changing production ChatGPT/Plan routing.

## Independent lecture-note prototype

The repository also contains a standalone filesystem-only prototype in
[`lecture_note_pipeline`](lecture_note_pipeline/README.md). It extracts PDF slide text,
transcribes chronological local audio windows, aligns speech to slides, and produces
evidence-linked Hungarian notes. It has no dependency on the desktop application,
Neptun, Moodle, Academic, Materials, or their sessions and controllers.

## Independent preparation and one code

Neptun stays visible from startup. Its normal username/password stage and the
API agent's username/password stage prepare in parallel. The overlay and status
bar report each route separately:

- Neptun: preparing, awaiting TOTP, authenticated, or failed.
- API agent: preparing, awaiting TOTP, verifying, authenticated, or failed.

Only when both routes are waiting for a code does a **centered, non-blocking
TOTP popup** appear over the visible Neptun page. Enter one fresh six-digit code.
It is dispatched to both second stages without repeating preparation, and the
application clears its field and releases the code after use. During second-stage
completion Neptun is shown as preparing, while the API agent is verifying.

Neptun authentication requires visible authenticated header/account or logout
controls on the trusted origin, confirmed on consecutive checks. It does not
require a specific redirect URL. A brief reappearance of the login form during
navigation is not treated as rejection. After an automation failure, passive
DOM-only observation can recognize late or manually completed authentication;
it submits nothing and performs no keepalive or API requests.

The API agent is authenticated only after its second-stage request **and**
`get_student_trainings(session)` both succeed. A failed training read is an
API-agent failure, even if the token request succeeded. Only the active training's
human-readable name is shown, with no IDs. A successful read with no active
training still verifies the API route but displays a safe missing-training notice.

Only both authenticated states dismiss the popup automatically and enable the
Copilot workspace. The status bar continues to distinguish the two routes.
These are login/verification results, not ongoing server-session expiry monitoring.

## Partial success and retry

If Neptun authenticates but the API agent fails, the app preserves the working
Neptun page and displays **Neptun connected; API agent unavailable**. The inverse
case shows **API agent connected; Neptun unavailable** and retains the verified
API session. On failure the code controls disappear and the compact status card
moves out of the center so Neptun remains usable.

**Retry both logins** explicitly restarts the entire preparation flow: the old
API state is closed and Neptun receives a fresh empty private profile. A new code
is requested only after both preparations finish again. No automatic reset
replaces a working Neptun page, and no previous code is resubmitted.

CAPTCHA/anti-bot controls stop automation. No challenge is solved, bypassed or
retried automatically. Retry is disabled for detected challenge/rate-limit cases;
manual completion remains in the genuine Neptun page. Late authenticated-page
signals correct the Neptun status without falsely claiming API-agent success.

## Live manual test

1. Launch Copilot and observe the two preparation statuses over visible Neptun.
   Confirm no TOTP input appears while either route is still preparing.
2. Wait for both **awaiting TOTP** statuses. Confirm the app's code popup is
   centered, non-modal, and above Neptun's actual second-factor page.
3. Enter a fresh code. Confirm that a visible Neptun account header/logout control
   produces **Neptun: authenticated**, including if the URL has not yet changed.
4. Independently check **API agent: verifying**, then **authenticated**. Open
   Copilot's Session section and confirm the active training's human-readable name.
   A Neptun screenshot alone is not proof of API-agent success.
5. If the API authentication or training read fails, verify Neptun remains usable
   and **Neptun connected; API agent unavailable** appears. The workspace must
   remain disabled. Click **Retry both logins**, wait for both preparations, and
   supply a new fresh code. Verify a browser failure with an authenticated API
   agent reports the inverse state rather than calling both disconnected.
6. Resize the window, open/close the workspace after joint success, and confirm
   status reporting does not expose codes, credentials, IDs or response details.

Live dual authentication and partial live failures still require this test.
Automated checks use synthetic responses/DOM, not real credentials.

## Implementation and boundaries

- `companion/login_coordinator.py`: explicit per-session states, joint readiness,
  joint success, partial outcomes and user-triggered full retry.
- `companion/controller.py`: private API session, worker requests and required
  read verification; no raw exceptions or session objects reach widgets.
- `companion/browser_login.py` / `browser_scripts.py`: bounded ordinary login
  actions, authenticated-control detection and passive completion observation.
- `companion/login.py` / `browser_view.py`: centered TOTP popup and visible page.
- `companion/window.py` / `session_view.py`: independent status display and gating.

Browser and API cookies, bearer tokens, local storage and session data are never
copied or synchronized. Credentials remain local/in-memory. No codes, credentials,
HTML, response bodies or authenticated requests are logged or persisted. Python
cannot guarantee physical memory erasure. Calendar, QR/TOTP,
planning are unchanged by the login flow. Registration now has a separate,
explicitly reviewed and armed workflow described below. No automatic TOTP
generation or anti-bot bypass has been added.

## Manual-duration keepalive

After normal dual login, Session → Keep alive offers a duration of 1–120 minutes,
Start keepalive, and Stop. Both contexts independently POST to GetNewTokens and
GET Calendar/GetNewAllAppointmentInvitations: immediately on Start, then every
five minutes. Tokens and cookies remain in their own contexts. Separate status
indicators, countdowns and verified-cycle counters show progress. Windows idle
sleep is prevented only during the run; the display may turn off. Expiry, Stop,
logout, failure or app close ends the run and releases that request. Timed login
remains unimplemented. See [the exact keepalive checks](KEEPALIVE_TESTS.md).

## Offline verification

Register now loads live future-term subjects and courses through the existing API
session. It offers live term/category/curriculum options, expandable course cards,
and an ordered human-readable plan. Catalogue requests are GET-only. Register's
**Preflight / review** and **Arm preset** controls authorize an immutable,
persistent SubjectSignin plan with fresh resolution and STOP_ON_ERROR. The host
creates and verifies a one-shot Windows wake/relaunch task, so it can be closed
overnight. Stay logged in to Windows and enter the normal Neptun TOTP after wake
if requested. Fresh preflight needs no second approval. **Cancel preset** revokes
authorization and removes the task. Planner cannot arm or execute writes.
See [persistent presets and the manual sleep/wake checklist](REGISTRATION_PRESETS.md),
[executor protocol](SCHEDULED_REGISTRATION.md)
and [the catalogue lookup checks](SUBJECT_LOOKUP_TESTS.md).

```powershell
python -m compileall -q companion neptun_app.py
python preset_check.py
python ui_smoke_check.py
python subject_lookup_check.py
python keepalive_check.py
python browser_keepalive_check.py
python login_integration_check.py
python synced_login_check.py
python browser_login_check.py
```

Browser checks use Chromium and a loopback-only synthetic page; they need local
subprocess/server permissions. API checks mock credential loading and all requests.
Avoid broad test discovery: the old `test_*.py` scripts perform live API operations.
WebEngine is included in the declared PySide6 range. Repair missing dependencies
in the same Python environment with:

```powershell
python -m pip install --upgrade --force-reinstall -r requirements.txt
```
# Phase 6 local ChatGPT provider

Phase 7 now makes the router authoritative. Open **AI settings** to connect
ChatGPT/Copilot API, refresh credits, choose API-only lecture AI, and explicitly
authorize paid fallback (OFF by default). API-only Plan remains unsupported.
See the [Phase 7 runbook](docs/ai_architecture_audit/20_phase7_authoritative_routing_pilot_ux.md)
and run `python -B ai_routing_phase7_check.py` for offline verification.

See [the Phase 6 integration/runbook](docs/ai_architecture_audit/19_phase6_chatgpt_provider_integration.md)
for the local text/visual execution contract, explicit Plan ChatGPT adapter,
development-only direct API compatibility flags and opt-in live smoke commands.
Run `python -B chatgpt_provider_phase6_check.py` for the offline checkpoint.
No automatic paid fallback or backend ChatGPT token transfer is enabled.

