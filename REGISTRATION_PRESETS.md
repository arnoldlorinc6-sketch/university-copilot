# Persistent registration presets

Register now uses **Preflight → Arm preset → Windows wake/relaunch → normal
Neptun login/TOTP → automatic fresh preflight → Ready → existing executor**.
The Arm dialog is the consequential authorization. Relaunch and refreshed
preflight do not require a second approval. Planner cannot arm a preset.

Choose the registration datetime and a wake lead of 1–30 minutes (default 10).
The computed wake time must still be in the future when arming. The confirmation
shows both times with UTC offsets, the complete ordered human-readable queue,
and current warnings. Registration writes remain sequential, freshly resolved,
and STOP_ON_ERROR, with no retry or rollback. New non-blocking warnings are
allowed by preset authorization; changed selections, ambiguous identity,
registered/signed courses, conflicts and other existing blockers abort.
Schedule changes after the wake-time preflight still block final execution.

Arming completes only after atomic persistence and successful creation and
verification of the Windows task. A failure leaves the ordinary queue intact
and reports a fixed, sanitized error. Only one active preset is supported at a
time. Cancel it before authorizing another.

## Close, reopen and cancel

After successful arming, closing Copilot leaves the preset and task intact.
The close notice states: “Preset remains scheduled; University Copilot will
relaunch around <wake time>.” Closing while task installation is in progress
waits responsively for its result. **Cancel preset** is separate: it revokes
authorization first, then removes/disables the task. Cancellation does not
recall requests already sent and never implies rollback.

On manual reopening, Register restores the authorized queue and both times.
The queue cannot be edited/reordered until the preset is cancelled. Status and
cancellation remain accessible even if Neptun login has not completed. If another
Copilot process owns preparation/execution, the second window observes status
and can cancel, but cannot execute. A normal manual startup after the target
does not initiate a late attempt.

Closing the preparation window after its wake time does not repeat the one-shot
launch. The close notice explains this; reopen before target to resume the same
authorization. A crash during preparation likewise requires a relaunch rather
than an automatic restart loop.

If Copilot stays open, its existing Qt timer starts preparation at the wake time.
Windows Task Scheduler remains the wake/relaunch mechanism. No same-process
waitable wake timer or automatic Sleep button was added.

## Preparation and timing

The task launches this same application with:

```text
<absolute pythonw.exe> <absolute neptun_app.py> --resume-registration-preset <opaque id>
```

The task uses the codebase's working directory. Its action contains no course
details or authentication material. Moving the codebase/interpreter after arming
invalidates this configuration; cancel and arm again after moving it.

The normal host startup submits the existing configured username/password and
starts independent Neptun and Moodle authentication. Preset readiness requires
verified Neptun API authentication, not Moodle success. The existing synchronized
Neptun TOTP dialog is brought forward and Windows is alerted when it is ready.
TOTP is never generated or persisted. Existing login challenge and prompt
timeouts still apply; use the ordinary retry flow if necessary. The wake lead
does not extend a server-side MFA challenge's lifetime.

After authentication, fresh non-writing preflight runs automatically. A Ready
notification can show refreshed warnings, but its Close button is informational;
it does not gate execution. During preparation, a scoped idle-sleep inhibitor is
used, and the existing dual-session keepalive is started if available and not
already running. Only a keepalive run started by the preset is stopped at preset
completion. No session/cookie/token sharing is introduced.

A preparation launch later than the wake time is allowed. The named constant
`REGISTRATION_LATE_GRACE_SECONDS = 30` governs lateness relative to registration:
Ready before target waits; Ready up to 30 seconds late executes once immediately
and records lateness; later readiness becomes Missed. Missing authentication
sends no SubjectSignin. No automatic retry or catch-up after the grace window.
Network work and final validation take time, so this is not a sub-second timing
guarantee.

## Storage and crash boundaries

Presets live in `%LOCALAPPDATA%\UniversityCopilot\RegistrationPresets`.
Each record contains a version, opaque ID, ordered human-readable intent,
SHA-256 authorization fingerprint, absolute target/wake times and local offset
representations, wake lead, armed timestamp, task identity, lifecycle state,
attempt marker/lateness and sanitized results. No authoritative server GUIDs,
credentials, TOTP, cookies, tokens, Requests/WebEngine state or Moodle/SAML
material are persisted.

Same-directory temporary writes, flush/fsync and atomic replacement protect
updates. A Windows current-user DPAPI seal covers the full record including
lifecycle state; validation checks the exact authorization fingerprint and time
relationships. Corruption, unsealable records, unexpected fields and mismatched
identity fail closed. This protects against accidental edits and other Windows
accounts; it is not a defense against malicious code already running as this
same user. Restoring old filesystem backups is outside the at-most-once guarantee.

A per-preset process lock prevents simultaneous owners. A separate transaction
lock protects atomic state transitions. The **executing** attempt marker is
committed before launching the existing registration worker. A crash with this
marker prevents replay: the next owner records an interrupted/uncertain failure
and asks the user to inspect Neptun. A crash during preparation may resume the
same authorization within the permitted window. Workers consult durable state
between operations and immediately before each write, so cancellation from
another window prevents further requests once observed. Already-sent requests
can still complete.

Terminal states revoke authorization and trigger task cleanup. Cleanup failure
is reported; the inactive record still prevents execution. Results survive in
the sealed history and appear on reopening. A scheduled-resume window closes
one minute after terminal completion; ordinary manually opened windows remain
open. Task Scheduler also limits the scheduled process to two hours. Unfinished
installation or interrupted execution is never silently retried.

## Windows task and power requirements

The adapter uses Task Scheduler 2.0 COM through a constant PowerShell script;
variable inputs are JSON on stdin, never interpolated shell commands. It creates
a current-user, least-privilege, InteractiveToken task without a Windows password,
with a single time trigger, WakeToRun, StartWhenAvailable, IgnoreNew concurrency,
no repetition/restart policy, and the exact absolute launch paths. The stored
native definition and current-user ownership are verified. Expired tasks have a
cleanup deadline as a fallback if the application never launches.

Supported scenario: **Windows user remains logged in; machine enters normal
sleep; wake timers are permitted by Windows power settings and hardware**.
The application does not change the power plan. Wake/display/foreground behavior
depends on Windows; the display can remain off and the user may need to unlock
the existing session to enter TOTP. There is no guarantee for shutdown, hibernate,
logout or reboot recovery. Hardware sleep/wake and actual task registration must
be validated on this machine using the checklist below.

Microsoft references: [WakeToRun](https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-waketorun),
[interactive task registration](https://learn.microsoft.com/en-us/windows/win32/taskschd/taskfolder-registertaskdefinition),
[StartWhenAvailable](https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-startwhenavailable),
[DPAPI protection](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata).

## Validation

`preset_check.py` uses fake tasks, temporary stores and synthetic Neptun responses.
`preset_check.py --native` constructs the actual COM task definition, validates
its settings, rejects WakeToRun=false, and checks DPAPI round-trip/tampering. It
does **not** register a task, sleep/wake the computer, authenticate or submit any
Neptun registration. Existing explicit check scripts are used; do not discover
legacy live `test_*.py` files.

Development validation: **378 offline/synthetic checks passed** (50 preset
checks plus 328 existing checks, including the updated startup wiring), along
with compileall and the non-registering native COM/DPAPI check. Actual task
registration, overnight relaunch and hardware sleep/wake remain manual checks.

### A. Awake launch test — manual

1. Open Copilot, sign in normally and build a valid queue.
2. Choose a registration time about 15 minutes ahead and wake lead 10 minutes.
3. Preflight, review the complete Arm dialog once, and explicitly Arm preset.
4. In Windows Task Scheduler, verify the displayed `UniversityCopilot-Registration-<id>`
   task exists, has the right wake time, WakeToRun, interactive current-user
   execution and absolute application paths.
5. Close Copilot completely; remain logged in and keep Windows awake initially.
6. Verify automatic launch at the wake time and restoration of the preset.
7. Verify normal automatic username/password preparation, then enter TOTP if
   requested. Verify automatic fresh preflight → Ready with no second approval.
8. This authorization permits real writes at target. For a launch-only check,
   explicitly Cancel preset before target and verify task removal.

### B. Sleep/wake and real closed-period rejection — manual

1. Arm another future preset, verify its task, close Copilot and put Windows into
   normal sleep while remaining logged in.
2. Verify waking and automatic Copilot launch around the preparation time.
3. Unlock the session if needed, enter the existing TOTP prompt and verify
   automatic fresh preflight → Ready without another approval.
4. If deliberately allowing this authorized test to reach Neptun, verify one
   execution at target. While registration is closed, the expected outcome is
   the real “no registration period” business rejection, displayed in the result
   popup. Verify STOP_ON_ERROR, no retry, persisted results and task cleanup.

### C. Cancellation — manual

1. Arm a further future preset and close/reopen Copilot.
2. Before wake time, select Cancel preset in Register (available before Neptun
   login completes).
3. Verify the preset is Cancelled, the task is removed/disabled, and no automatic
   launch or execution occurs for that preset.

No live registration or actual sleep/wake test is performed by development checks.
