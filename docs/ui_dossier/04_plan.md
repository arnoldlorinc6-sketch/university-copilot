# Plan

## Purpose

Plan turns a confirmed term/recommended-semester/group context and a natural-language preference into up to three schedule candidates. It explains trade-offs, renders a weekly calendar, and can save only an explicitly approved complete candidate to Register.

## Layout

Top: confirmed-context label, term selector, semester and group fields, **Load terms**, and **Confirm context**. Middle: a 1:2 splitter with formatted conversation on the left and weekly calendar on the right. The calendar has A/B/C option buttons and hover details. Bottom: prompt field, **Send**, **Cancel**, then **Approve selected option**, **Save plan to Register**, and **Research settings…**.

## Inputs and outputs

Inputs are term, integer semester/group, free-text preference, selected candidate, and a local Research Assistant directory. Output is markdown-rendered assistant text plus candidate calendar blocks, score/trade-off labels, fixed registered items, unresolved items, and coverage limitations.

## Control behavior

- **Load terms**, **Confirm context**, **Send**, selectors, and settings are disabled during a planning worker operation; **Cancel** is enabled.
- Invalid integer context is explained in chat.
- Editing term/semester/group or switching option revokes prior approval.
- **Approve selected option** requires unchanged confirmed context and a selected candidate that is verified, complete, and has courses.
- **Save plan to Register** requires that exact candidate object to remain approved. It changes only the local Register queue and never writes to Neptun.
- **Research settings…** writes only the chosen directory reference; it does not expose credentials.

## States

Unbound/sign-in required; context absent; loading terms; confirming context/live mandatory facts; ready for request; generating; A/B/C results; partial/incomplete candidate; complete candidate; approved; saved; cancelled; service/configuration failure; Neptun-session reset. A session reset clears facts, evaluation, and approval.

## Preservation rules

The calendar and explanation are complementary. Approval must be tied to the exact visible context/candidate and revoked by relevant changes. Unknown times, unresolved requirements, or incomplete catalogue coverage must remain visible and must block approval/save where they do today.

![Populated synthetic Plan state](screenshots/plan_fixture_populated.png)

