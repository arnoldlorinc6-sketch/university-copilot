# Planning rejection diagnostic — 2026-09-13

Historical findings below describe the behavior before the supplied PLANNER RULES
were implemented. See `PLANNING_ASSISTANT.md` for the revised rules and successful
live partial-calendar acceptance check.

Request: “give me a layout of my mandatory courses for 2026/27/1, semester 1, group 15”.

## Scope

The only product change is subject-name presentation in chat, calendar entries
and calendar explanations. Planning rules, subject queries, registration
handling, scoring, approval and authentication behavior are unchanged.
`planning_diagnostic_app.py` is an optional diagnostic launcher, not used by
`neptun_app.py`. It records only catalogue endpoint/status and allowlisted
subject/course facts in `debug/planning_api_diagnostic.json`. It does not record
login calls, tokens, cookies, headers, query identifiers or full responses.

## Confirmed from code and offline execution

1. `PlanningReader.search()` sets `mandatory=True` for every category-1
   (Mintatantervi) result. This is an application classification, not a separately
   validated per-subject compulsory-status field from Neptun. The handover maps
   category 1 to the compulsory UI category; that mapping alone does not establish
   which individual subjects must be taken together.
2. The engine applies the original v1 rules uniformly to such subjects:
   Gyakorlat requires numeric prefix 15 before `/` (plain `15` also passes),
   and Elmélet requires whole numeric code 2 (`2`, `02`, `002` pass).
   A common course numbered `1`, or other numbering convention, does not pass
   these group rules. Whether exceptions should exist needs separate evidence.
3. Any missing eligible required type or unhandled other type makes the engine
   return before combination enumeration. This produces zero candidates and
   `visited=0`; it does not establish a timetable collision. Synthetic cases
   reproducing these branches are in `debug/planning_diagnostic_offline.json`.
4. Vizsgakurzus needs explicit handling under the original planning v1 rule.
   Register's earlier optional-exam-course behavior is separate and is not
   automatically inherited by the planning engine.
5. The Other course choices control rejects Elmélet/Gyakorlat overrides. It can
   address the exam-course choice, but cannot resolve missing group-15 practice
   or lecture-2 eligibility. The earlier agent response overgeneralized that
   control's usefulness.
6. An unknown fixed time alone does not necessarily remove all candidates:
   the offline probe returns an unverified candidate, which cannot be approved.
   In combination with a missing required type, the earlier return produces
   no candidates. Missing/invalid normalized time does not by itself prove
   that the server omitted the raw meeting information.

## Live diagnostic

The first in-app diagnostic was submitted after normal login, but a subsequent
read returned “API session unavailable or access denied”. That message covers
HTTP 401 and 403, and the normal error text does not identify the endpoint.
It must not be attributed specifically to token expiry without evidence.
A fresh diagnostic-only app session completed successfully. The original
denial could not be reproduced, so its exact endpoint/status remains unknown.

### Completed live evidence

The diagnostic prompt ran in the signed-in application. `Terms`,
`SchedulableSubjects` and all 13 `GetSubjectsCourses` requests returned HTTP 200.
The catalogue contained 13 subjects: 7 registered, 6 unregistered. The registered
subjects contributed 12 signed courses. All six previously reported blockers
were present and unregistered:

| Subject name | Actual returned courses | Why the current engine rejects it |
|---|---|---|
| Orvosi alapkészségek és pályaszocializáció | Gyakorlat `01`–`12`, with times | None has numeric prefix 15. |
| Orvosi személyiségfejlesztés és pályaszocializáció | Gyakorlat `01` | Prefix 1 does not equal 15. |
| Semmelweis Szimpózium | Elmélet `00` | Numeric lecture 0 does not equal 2. |
| Szaknyelvi alapvizsga angol orvosi szaknyelvből | Vizsgakurzus `01` | Explicit other-type handling required by planning v1. |
| Szaknyelvi alapvizsga német orvosi szaknyelvből | Gyakorlat `01` | Prefix 1 does not equal 15. |
| Testnevelés I. (the unregistered catalogue entry) | Gyakorlat `Egészségügyi felmentett 1.` | The code is not a numeric group-15 prefix. |

The catalogue also contains a different, registered entry titled **Testnevelés I.**
This is direct evidence that a title can refer to distinct catalogue entries.
The reads do not establish that the unregistered exemption entry and both
language-exam subjects must all be taken by this student. That needs a separate
subject-scope decision; none was made in this diagnostic.

For **Mesterséges intelligencia, mint tanulási segédeszköz**, the signed Gyakorlat
`15` has raw `classInstanceInfos: []`. Its unknown time is therefore caused by
an empty meeting list returned by this endpoint, not rejection of a populated
meeting list by the parser. This does not establish that no timing information
exists elsewhere in Neptun. No additional endpoints were investigated.

The live agent reported `visited=0`, `candidates=0`, `truncated=false`. A separate
deterministic replay of the captured facts reproduced the same six selection
blockers plus the unknown fixed time. There was no combination search or
truncation. The replay result is in `debug/planning_diagnostic_result.json`.

The underlying mismatch is that a request for a weekly layout is routed through
an all-subject registration-plan evaluation. Unresolved new-course choices stop
the evaluation before it can return a candidate containing the already registered
classes. The calendar consequently has no candidate to display. Neither the
selection rules nor this all-or-nothing behavior were changed.

Evidence artifacts:

- `debug/planning_diagnostic_prompt.txt`: diagnostic submitted to the agent
- `debug/planning_diagnostic_live.txt`: completed in-app diagnostic conversation
- `debug/planning_api_diagnostic.json`: endpoint/status and allowlisted live facts
- `debug/planning_diagnostic_result.json`: independent deterministic replay
- `debug/planning_diagnostic_offline.json`: synthetic rule-isolation cases

The live response now uses the subject names throughout its blocker table and
explanations. The normal launcher remains `neptun_app.py`; only the optional
diagnostic launcher records the catalogue trace.

## Name-only fix and validation

`planner/presentation.py` maps verified subject codes and internal references to
their known titles in one display-only pass, including Markdown-escaped codes.
It preserves course codes, does not rewrite underlying facts/tool arguments,
and falls back to a code if the title is missing. `planner/runtime.py` now asks
for subject titles and applies the formatter to the displayed answer.
`companion/week_calendar.py` uses the same names in entries and explanations.

Validation: 24 planning checks and 4 UI checks passed. The new checks cover
escaped codes, reference boundaries, course-code preservation, actual mocked
agent output, calendar labels and unchanged evaluation objects. A separate
synthetic diagnostic-probe check confirmed preservation of normal responses
and access-denied errors, and omission of authentication fields/private IDs.

Potential changes to subject scope, per-subject course rules, exam handling or
unknown-time behavior remain diagnostic recommendations only.
