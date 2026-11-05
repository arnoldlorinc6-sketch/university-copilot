# Neptun mandatory-message acknowledgement

The **Skip all** button is controlled by `GET /hallgato/api/Messages/Mandatories`.
A nonempty normalized list means blocked; an empty list means normal. No heading,
button label, DOM selector, screenshot, or page wording determines message state.
The compact button floats 16 pixels from the bottom-left corner of the Neptun
surface, with a red border and reddish-gray background, and follows window resizing.

## Correction and session context

The previous implementation placed the API read behind two incorrect gates:
an exact DOM text match and `SessionController.authenticated`. Consequently it
could omit the read entirely even while the embedded browser was logged in.
There was no recorded diagnostic from the reported login to distinguish which
gate failed on that occasion. Both architectural failure paths are now removed.

Browser and HTTP-agent login sessions are intentionally independent; there is no
existing cookie/token synchronization to wait for. This feature uses the already
authenticated embedded browser context directly, following BrowserKeepalive's
in-page request pattern. `BrowserMandatoryAccess` sends same-origin fetches with
the page's existing access token and cookies. The token stays inside the page;
no token/cookie copying, login, refresh, or storage updates are introduced.

Only trusted Neptun-origin session readiness is probed (token presence as a
boolean). Readiness is not evidence that messages exist. Normalized API metadata
and HTTP status cross the Qt boundary; raw bodies and secrets do not. The worker
uses `MandatoryMessagesClient` through the requests-like browser bridge, while
WebEngine calls remain on the Qt thread. Each request has a 15-second abort and
bounded bridge timeout. Navigation cancels queued/in-flight work and invalidates
old results; an already accepted server acknowledgement cannot be recalled.

## State and visibility

- UNKNOWN: session not ready or API failure; hidden, never interpreted as empty.
- CHECKING: API request in progress; hidden.
- BLOCKED: verified nonempty list; visible and enabled.
- PROCESSING: confirmed operation in progress; visible but disabled.
- NORMAL: verified empty list; hidden.

Session readiness is observed once per second, with API reads every five seconds
while healthy. Navigation/session invalidation immediately clears visible state.
A future browser login can show the button again. Auth, network, malformed data,
and other API failures produce UNKNOWN and a notice in the existing status bar.
Failures permit at most three checks, then pause until a page/login/session-ready
transition. No background POSTs or infinite failure retry loop are introduced.

## Confirmed processing

Clicking opens a count-bearing confirmation, defaulting to Cancel. Only the
confirmed message/post pairs are eligible; new arrivals need another confirmation.
The normalized client methods remain:

- `get_mandatory_messages()` -> typed message ID, post ID, subject, sender, date.
- `mark_message_processed(message_id, post_ids)` ->
  `POST /hallgato/api/Messages/{messageId}/Posts/Processed`,
  body `{"postIds": ["postId"]}`. Only HTTP 204 counts as acknowledgement success.
- `skip_all_mandatory_messages(approved, confirmed=True)` refetches, processes
  eligible pairs once, collects failures, then rechecks the official GET endpoint.

There is no fabricated bulk endpoint or automatic POST retry. Known successful
pairs are not repeated by that client. Stale 404s are reconciled by the final read;
401/403 stops processing. A failed final read cannot report success. Partial
completion reports counts, retains remaining items and keeps Skip all available.
Full completion hides the button and requests an ordinary browser reload; Neptun
itself advances to its normal interface. Built-in Neptun message UI is untouched.

## Validation

- `python -B -m pytest -q tests/test_mandatory_messages.py tests/test_mandatory_messages_state.py`
  -> 27 passed: endpoint/payload/204, confirmation, partial/stale/auth/malformed/
  network/concurrent calls, API-based visibility without DOM or HTTP-agent login,
  delayed browser readiness, bounded failures, navigation, empty completion,
  partial completion, future login and stale worker callbacks.
- `python -B mandatory_messages_browser_check.py` -> 6 passed: actual WebEngine
  JavaScript and authenticated fetches against a loopback-only fixture. Tests
  include no matching page text/markup, zero/one/two items, delayed browser
  authentication, confirmed per-message POSTs and partial processing. Synthetic
  token stays in an off-the-record fixture browser. No university server is used.
- Login integration 7, synchronized login 11, startup auth 5, automatic TOTP 9,
  UI smoke 6, browser login 12 and Keepalive 16 -> 66 regressions passed.

Total: 99 tests passed. WebEngine fixtures require execution outside the sandbox
because sandbox rendering fails; graphics warnings also occur on successful runs.
No real Neptun messages were processed. Login/password/TOTP, session refresh,
browser profiles, Keepalive, Register, Plan, Moodle and AI logic are unchanged.

Live acceptance: restart the app, complete normal browser login and confirm Skip
all appears for pending mandatory messages. Cancel leaves them untouched. Only
confirm when ready to acknowledge; completion must reload and remove the button.
No screenshot or wording matching is required.
