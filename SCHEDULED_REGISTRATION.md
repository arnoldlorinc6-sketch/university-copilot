# Scheduled Neptun registration

The production host now wraps this executor with **persistent registration
presets and Windows Task Scheduler wake/relaunch**. See
[REGISTRATION_PRESETS.md](REGISTRATION_PRESETS.md) for the current Arm/Cancel
workflow and manual validation checklist. The open-app-only lifecycle and UI
instructions below describe the earlier baseline controller, retained for
executor regression checks; they no longer describe the host's preset lifecycle.

Register's ordered queue now supports **Preflight / review → Confirm registration
· arm schedule → automatic execution at the chosen local trigger time**. The
application must remain running and authenticated. Arming explicitly authorizes
real Neptun registration requests; there is no second prompt at the trigger.

## Controls and validation

The bottom-right controls provide local date/time including seconds, preflight,
arming, disarming and countdown. Preflight reviews and registration results appear
in pop-up dialogs instead of a permanent report pane. Result notifications do not
block the UI or execution. The confirmation
dialog displays the complete ordered queue, target with UTC offset, subjects,
course types/codes, blockers and warnings. Arming is disabled until preflight
succeeds. Selecting courses or saving a Planner option remains a local operation.

The queue is locked while armed or executing. Disarm to edit it. Plan/date changes
and API-session reset invalidate review and arming. A consumed arm cannot trigger
twice. The datetime starts final validation; it is not an exact write instant.
Network work follows sequentially with no sub-second guarantee. Wall-clock changes
affect the trigger. No armed task survives shutdown; no wake, scheduled app launch
or unattended TOTP is implemented.

Preflight blocks missing/ambiguous subjects or course type/code matches, missing
IDs, mismatched relationships, already registered/signed selections, unavailable
registration state, duplicate selections/subjects, incomplete Elmélet/Gyakorlat
selection, truncated searches and reliable timetable overlaps. Vizsgakurzus stays
optional. Exact codes retain leading zeros. Multiple elective curricula require an
explicit human-readable curriculum choice.

Following the supplied v0.4/v0.5 references, **full, waiting-list, not-started and
requirement-text flags are visible warnings**, acknowledged by arming. Neptun
decides whether those warnings imply rejection. This permits the requested
closed-period acceptance test to reach SubjectSignin. Unknown/unparseable times
warn without inventing conflicts. Conflict checks cover the queue only, including
different types within a subject in the same term, not the entire registered
timetable. Changed schedules or newly introduced warnings require fresh review.

## Boundaries and protocol

- `companion/registration.py`: immutable human-readable intent and safe review/result
  models; fresh resolution, conflicts, response normalization and STOP_ON_ERROR.
- `companion/registration_controller.py`: workers, explicit review/arm state,
  absolute timestamp with a 250 ms Qt timer, cancellation and shutdown.
- `companion/registration_panel.py`: date/time, human confirmation and report.
- Existing `register_view.py`, `controller.py` and `window.py`: queue binding,
  session invalidation and lifecycle hooks. Catalogue/Planner algorithms, login,
  keepalive and Moodle session behavior are unchanged.

No Planner/LLM tool was added. Only Register's explicit confirmation arms execution.
The old unconnected scaffolding in `companion/services.py` is not used.
`queue_intent()` copies only display intent and local blocking state, ignoring
any UI/planner metadata IDs. No payload is persisted as registration authority.

Every resolve calls existing `refresh_tokens()` on the private controller-owned
Requests session, then reads fresh `Terms`, `SubjectTypes`, elective `Curriculum`
when needed, `SchedulableSubjects`, and `GetSubjectsCourses`. The existing
`SubjectApi` GET implementation is reused without catalogue caches. A 50-row result
page blocks because uniqueness cannot be proven. The resolved subject supplies
write term/curriculum IDs, matching the reference; numeric search labels are not
substituted for these identifiers.

Preflight sends **no SubjectSignin**. It may POST GetNewTokens as part of existing
authenticated-session refresh. At the trigger the complete plan is checked again,
then each subject is freshly resolved immediately before its write. Resolution
and that subject's write run under the existing SessionAccess lock. New IDs are
used; changed IDs alone do not invalidate human-readable intent.

At most one POST per subject targets
`/hallgato/api/SubjectApplication/SubjectSignin`, with fresh `courseIds`,
`curriculumTemplateId`, `curriculumTemplateLineId`, `subjectId`, and `termId`.
Absent optional curriculum values are null. Redirects and transport retries are
not permitted. A validation failure, business rejection or uncertain result stops
the queue; later subjects receive no write, and earlier successes remain.

Safe results include identity, stage, request-attempt flag, HTTP status, application
result, sanitized notifications and warnings. Structured notifications remain
visible on HTTP 500. Success follows the supplied HTTP-success/no-type-3-error
contract, also rejecting unrecognized bodies and explicit negative outcomes.
It reports server acceptance, not a separate post-registration audit. A timeout
after sending is **unknown**, not proof of failure; inspect Neptun before approving
another attempt. No retry or rollback is assumed.

No raw exceptions, request/body dumps, headers, cookies or tokens reach the UI.
Notifications are plain text, bounded, stripped/redacted for sensitive markers,
known session values, links and opaque values. No authentication material crosses
Requests/browser or Neptun/Moodle boundaries.

## Session and shutdown

There is no unattended fresh login. If the existing API session cannot refresh,
execution stops with a normal-sign-in message. This patch does not add the earlier
proposed general automatic API keepalive; existing optional keepalive still works.

Disarm cancels before the trigger. Closing/resetting invalidates pending work; a
request already sent cannot be recalled. The current bounded request drains while
Qt processes events, and remaining writes stop. Earlier results remain visible
while the app is open. Reports are not persisted across application exit.

## Offline checks

On 2026-09-23, **322 offline/synthetic checks passed**: 42 new registration checks
and all 280 existing explicit Neptun/Moodle checks listed below. Compilation passed.
WebEngine emitted GPU fallback diagnostics; its browser fixture suites passed.

Run `.\.venv\Scripts\python.exe registration_check.py`. Synthetic sessions block
live network and exercise the production service/controller/widgets: fresh IDs,
exact matching, stale/ambiguous selections, registration state, warning handling,
business/technical outcomes, STOP_ON_ERROR, no retries, conflicts/unknown times,
datetime validation, human confirmation, countdown/one-shot triggers, invalidation,
worker responsiveness, close during writes, privacy and session independence.
Fixtures also fail on uncaught exceptions inside Qt callbacks.

Existing checks rerun individually: `subject_lookup_check.py`, `planning_check.py`,
`ui_smoke_check.py`, `synced_login_check.py`, `login_integration_check.py`,
`keepalive_check.py`, `keepalive_diagnostic_check.py`, `sleep_inhibitor_check.py`,
`browser_login_check.py`, `browser_keepalive_check.py`, `startup_auth_check.py`,
`moodle_auth_check.py`, `moodle_package_check.py`, `moodle_shell_check.py`, and
`moodle_parallel_check.py`. Do not discover legacy live `test_*.py` files.

## Manual live acceptance — not performed during development

1. Launch `.\.venv\Scripts\python.exe neptun_app.py` and authenticate normally.
2. Build a deliberately valid Register queue with at least two subjects and their
   necessary courses, in the desired order. Choose courses you actually intend to
   register: this sends real writes if Neptun's registration period is open.
3. Set **Local registration trigger datetime** two or three minutes in the future.
4. Click **Preflight / review**. Check the time, order, exact selections, blockers
   and warnings. Resolve blockers; do not bypass them merely to reach a write.
5. Click **Confirm registration · arm schedule**, read the complete confirmation,
   and explicitly choose **Arm scheduled registration**.
6. Confirm the countdown and locked queue. Keep the app open and signed in.
   Disarm is available until execution starts; no click is needed at the target.
7. Observe final validation and the first SubjectSignin result. If registration
   remains closed as described in the prompt, the intended result is a sanitized
   registration-period rejection, possibly HTTP 500, with **request attempted**
   and **business_rejected**.
8. Confirm the next subject is **not_attempted**, with no automatic retry/rollback.
   A resolution/session error that prevented the POST does not satisfy this
   specific endpoint-acceptance test.
9. Confirm Neptun and Moodle surfaces/authentication remain usable. If any outcome
   is **unknown**, inspect Neptun before approving another attempt.

No live SubjectSignin request was performed during development. Actual period
state and server acceptance remain for user-initiated validation.
