# Keepalive

## Purpose and primary task

Keepalive maintains both the Neptun API session and embedded Neptun browser after normal login. Every cycle independently refreshes and verifies Calendar activity in both contexts. It does not sign the user in.

## Current layout and controls

- Connection label: “API agent authenticated/unavailable”.
- Active training and warning text.
- **Session mode** selector: **Keep alive** or **Timed session**.
- Keep alive page: duration spin box (1–120 minutes, default 60), **Start keepalive**, **Stop**, multiline status.
- Timed session page: intended local login/preparation datetime and duration. **Schedule · unavailable in preview** is disabled; explanatory text says automatic timed login is not implemented.

## Enablement and side effects

- **Start keepalive** is enabled only when API authentication and embedded browser availability are both true and neither refresh context is busy/blocked.
- Duration is disabled while running.
- **Stop** is enabled only while running and cancels both pending contexts immediately.
- Starting acquires the Windows sleep inhibitor, resets counters/report, runs one immediate cycle, then uses five-minute cadence.
- Each cycle has a 60-second deadline. Failure or timeout stops and blocks restart until normal login succeeds again.

## Visible states

The multiline status exposes API/browser status, remaining duration, next refresh, attempts, successful API/browser refresh counts, failed cycles, and a sanitized message. Important states are: login required, ready, refreshing, verified, user-stopped, duration complete, one-context failure, timeout, session reset, and diagnostic-report write failure.

## Must survive redesign

- Start remains an explicit user action.
- Both contexts must be ready before start.
- Independent success/failure remains visible; one context cannot mask the other.
- Stop remains immediate.
- Five-minute cadence, Calendar verification, maximum two-hour duration, and sleep-inhibitor lifecycle are behavior, not presentation.
- The visible Timed session is currently a nonfunctional preview and must not appear operational without implementation.

