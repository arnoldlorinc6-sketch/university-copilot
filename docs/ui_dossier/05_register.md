# Register

## Purpose

Register builds an ordered subject/course queue and optionally schedules one-shot Neptun registration. Search and selection are harmless reads/local edits; only the separately armed execution can send writes.

## Layout and inputs

The screen is a left/right splitter.

Left: Term, Neptun category, conditional curriculum, optional recommended semester, subject name/code, **Load catalogue**, **Search subjects**, status, and expandable subject result cards. Expanded cards group numerically sorted courses by type; `Elmélet` appears before `Gyakorlat`; registered entries show a green badge.

Right: selected registration plan list, **Remove**, **Move up**, **Move down**, followed by the registration panel: local trigger time (seconds shown), optional persistent-preset wake lead/time, **Preflight / review**, **Confirm registration · arm schedule** or **Arm preset**, and **Disarm/Cancel preset**.

## Selection rules

A subject enters the queue only when required displayed lecture/practice types are complete: require both `Elmélet` and `Gyakorlat` when both exist, otherwise the available one. `Vizsgakurzus` is optional. Multiple subjects can be ordered; duplicates and inconsistent subject/course choices are rejected. Opening one subject collapses other course lists and keeps scroll position.

## Registration state machine

`draft → preflight → reviewed | blocked → armed → executing → completed | stopped`.

- **Preflight / review** requires a nonempty complete queue, future time, and authenticated API session. It refreshes live identifiers/status and sends no registration write.
- A valid review opens a modeless review notice. **Arm** itself opens a modal authorization dialog containing exact queue/time, warnings, stop-on-error behavior, and the statement that real writes will occur later without another click.
- Queue/time changes invalidate review and disarm. While armed/executing the queue and time are locked.
- At trigger, the arm is consumed before a worker starts. Final validation and ordered writes run off the UI thread. Execution stops on first error, with no retry or rollback.
- Success, blocked review, stopped execution, and per-subject results appear in modeless dialogs rather than a permanent result pane.

Persistent presets add Windows wake/relaunch, a fresh automatic preflight after normal login/TOTP, a 30-second late grace period, and explicit cancellation. Closing the app does not silently cancel an installed preset; the user is informed.

## Must preserve

Exact-plan review, separate human authorization, future-time validation, disarm, ordered execution, live-ID refresh, sanitized results, no automatic retry/rollback, and visible partial success are hard requirements.

