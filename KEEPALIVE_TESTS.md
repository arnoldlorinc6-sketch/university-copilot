# Dual-session keepalive

After normal dual login, open **Copilot > Session > Keep alive**, choose 1-120
minutes (default 60), and press **Start keepalive**. Nothing starts automatically
on login or opening the panel. A run performs one immediate cycle, then uses
monotonic five-minute slots owned by Qt. Late ticks skip missed slots rather than
starting a burst of requests.

Each context independently POSTs `Account/GetNewTokens`, installs its own fresh
bearer, and GETs `Calendar/GetNewAllAppointmentInvitations`. The Requests worker
holds its existing session lock across both operations. The browser uses its own
page-local token and cookies; only allowlisted scalar results leave the page.
Its Calendar JSON is parsed and discarded in the page. Unrelated browser storage
is preserved. No navigation, simulated input, session sharing or registration
write is involved.

A cycle counts only when both contexts independently verify the complete
sequence. HTTP/auth, invalid-response, missing-token, storage, network, timeout
and unavailable-page failures stop the run, without retries or automatic login.
Each API request has a 15-second timeout; the browser fetch sequence has a
15-second abort timer and a 25-second Qt deadline; the coordinator has a
60-second cycle deadline. Local auth observations remain independent of API
success. They do not send network requests.

While a run is active, the Windows GUI thread requests `ES_CONTINUOUS |
ES_SYSTEM_REQUIRED` using `SetThreadExecutionState`. It never requests
`ES_DISPLAY_REQUIRED`. Stop, duration expiry, failure, session reset and exit
release the request. Unsupported platforms or API failures show a nonfatal
status. Release failure remains visible and release is retried on close.
No global power setting is changed. Explicit sleep/lid actions can still suspend
the computer; see [Microsoft's API documentation](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-setthreadexecutionstate).

Stop cancels queued API work and aborts browser work. A Requests call already sent
may finish on its original session; it cannot schedule more work. Shutdown waits
for that worker before destroying it.

## Explicit offline checks

Use the project virtual environment, not broad discovery of legacy `test_*.py`
files (some perform live requests):

```powershell
.\.venv\Scripts\python.exe -m unittest keepalive_check keepalive_diagnostic_check sleep_inhibitor_check
.\.venv\Scripts\python.exe browser_keepalive_check.py
.\.venv\Scripts\python.exe subject_lookup_check.py
.\.venv\Scripts\python.exe login_integration_check.py
.\.venv\Scripts\python.exe synced_login_check.py
.\.venv\Scripts\python.exe ui_smoke_check.py
.\.venv\Scripts\python.exe planning_check.py
.\.venv\Scripts\python.exe -m compileall -q companion neptun_session.py keepalive_live_check.py
```

Power tests inject fake Windows calls and never change real power state. Browser
tests use a loopback server and synthetic tokens/cookies, with local Chromium
permissions. They cover fresh authorization, cookie ownership, unchanged storage
and route, Calendar failures, cancellation, deadlines and metadata privacy.

## Live acceptance

Run `.\.venv\Scripts\python.exe keepalive_live_check.py`. This opt-in launcher
uses the normal application and login. It archives previous diagnostic files,
preselects 30 minutes, and waits for the user to press Start. It stops that run
at 27 minutes, then observes another 310 seconds for unexpected keepalive work.
It writes only scalar status evidence to `debug/keepalive_acceptance.json`.

Do not interact with embedded Neptun during the active run. Allow display-off.
Expect six independently verified cycles near 0, 5, 10, 15, 20 and 25 minutes,
then Stop at 27 minutes with sleep prevention released. After stopping, check
that Neptun is still authenticated and normal read-only page interaction works.
The launcher does not read page content or automate that usability check.

Inspect each context separately in `debug/keepalive_diagnostic.json`. A successful
browser result cannot prove API-session survival. Even success in this acceptance
run would not establish the API's exact inactivity timeout or which individual
request extends it. `sessionTimeoutInMinutes: 30` is metadata, not evidence of
a 30-minute browser inactivity window.

See [KEEPALIVE_DIAGNOSTIC.md](KEEPALIVE_DIAGNOSTIC.md) for the schema and actual
validation evidence. Offline fixtures alone do not establish live reliability.

