# Planning Assistant v1

## Conversation and calendar cleanup

Agent replies now render as GitHub-style Markdown using Qt's existing text
renderer (headings, emphasis, lists and tables). User messages remain literal
text. Raw HTML is disabled, message content cannot load images/resources, and
reply links do not navigate the embedded conversation.

The text panels below the calendar and the separate Other course choices row
have been removed. Unavailable times, unresolved requirements, criterion notices
and coverage explanations belong in the agent response. The compact calendar
summary still identifies incomplete layouts; approval/save checks are unchanged.

Optional/other course choices now use the chat input. For example, ask to select
exam course FM for a named subject, or to skip it again. The agent passes verified
choices in `evaluate_schedule.request.course_choices`; the service validates all
choices before applying them. Lecture/practice overrides, invented codes, choices
outside the current request and registered-subject changes are rejected. Choices
persist across turns unless changed/skipped, and reset with the planning context.
This changes only local planning preferences, never Neptun registration or approval.

The cleanup was checked with Markdown formatting and message-boundary tests,
actual SDK-tool invocation against offline fixtures, and rendering the previously
captured live layout. No new live login or OpenAI call was needed for this change.
Preview: `debug/planning_chat_calendar_preview.png`.

## Updated Mintatantervi rules — live acceptance, 2026-09-13

Implemented the supplied `PLANNER RULES.txt` after the failure diagnostic.
The live `SchedulableSubjects` response confirmed the exact subject `type` field:
10 entries were `Kötelező`, and 3 were `Kritérium feltétel` (Semmelweis Szimpózium
and the English/German language-exam subjects). All catalogue reads returned 200.

The original request for 2026/27/1, semester 1, group 15 now produces one partial
layout containing 12 signed course entries and 14 known meetings. The duplicate
Testnevelés entry no longer raises a missing-group issue. The two remaining
mandatory practices without a group-15 course are reported by name, and the
registered AI practice with an empty meeting list appears as unscheduled.
The calendar is displayed while approval/save remain disabled. Only one layout
is available because there are no eligible new-course alternatives in this capture.

34 planning checks, 18 Register/subject-lookup checks and 4 UI smoke checks passed.
The actual live evaluation was also rendered offscreen with its known meetings,
the Unscheduled panel and disabled approval controls. The live agent's final
sentence still suggested approval generically; the instructions were subsequently
corrected to recommend approval only for a complete verified candidate with new
courses. That final wording correction has not been rerun against the live model.

Acceptance artifacts: `debug/planner_rules_live_reads.json`,
`debug/planner_rules_live_result.json`, and `debug/planner_rules_calendar.png`.
`planner_rules_live_check.py` is an optional one-shot validation launcher: after
normal dual login it submits the original request, records the result, and removes
its catalogue recording hook. The normal `neptun_app.py` does not import it.

## Implementation and use

Changed implementation files: `planner/__init__.py`, `planner/models.py`,
`planner/context.py`, `planner/reader.py`, `planner/engine.py`, `planner/service.py`,
`planner/runtime.py`, `planner/controller.py`, `companion/plan_view.py`, `companion/week_calendar.py`,
`companion/controller.py`, `companion/window.py`, `companion/register_view.py`,
`requirements.txt`, and `planner_settings.json`. Validation files are
`planning_check.py` and the updated `ui_smoke_check.py`; this document describes
the boundary and limits. The existing keepalive and Neptun authentication code
were not changed for this feature.

Plan now uses the same Python Agents SDK pattern as the local Research Assistant:
`Agent`, closure-bound `function_tool` functions and asynchronous `Runner.run`.
The approved model is read from Research Assistant's existing `settings.yaml`;
its current value is `gpt-5.5`. The existing `OPENAI_API_KEY` is read in memory
from the process environment or that project's existing `.env`. No credentials
are copied, logged or added to a new `.env`, and Research Assistant is not imported.

`planner_settings.json` holds only the configured Research Assistant folder.
Use **Research settings…** in Plan if that folder moves. The runtime versions
match its installed environment: `openai-agents 0.19.1`, `openai 2.50.0`,
`pydantic 2.13.4`, `PyYAML 6.0.3`. They are pinned in `requirements.txt`.

## Use

1. Complete the normal dual Neptun login, then open Copilot > Plan.
2. Load live terms, fill recommended semester and group, and confirm. Alternatively
   enter `2026/27/1, semester 1, group 15` in chat. Missing, invalid or ambiguous
   values trigger a targeted question before mandatory subjects can be read.
   Recommended semester is 1–12; group is 1–24.
   Direct replies such as `1`, `first` or `1st` answer the pending semester
   question; `15` answers the pending group question. Numbers in timetable
   preferences do not change these fields.
   Group is saved by exact academic term in `data/planning_context.json`; a group
   from a different term is never reused. The active context stays visible.
3. Subjects whose returned `type` is `Kötelező` load as mandatory; the wider
   `Mintatantervi` category is not itself proof of mandatory status. Other types,
   including `Kritérium feltétel`, are communicated as notices, not new mandatory
   selections. Missing subject type is reported without guessing. Courses do not
   load eagerly. Ask to plan those
   subjects or search a named/optional subject. Multiple plausible name matches
   require a subsequent explicit subject-code choice. Elective curricula with
   multiple results also require the user's choice.
4. A weekly calendar appears beside the conversation, with **A**, **B**, **C**
   buttons for up to three ranked alternatives. Each shows its selected classes
   and fixed registered classes, Monday through Sunday, at their actual times.
   Hover over a class for full details. The assistant explains the differences
   and fit to the user's preferences in chat, instead of listing the catalogue.
   Fewer than three feasible alternatives are shown honestly. Missing times,
   failed constraints and search limits remain explicit.
   Partial layouts remain visible when required courses or times are missing.
   The conversation explains unavailable times and unresolved requirements.
   Vizsgakurzus is optional and omitted by default. To explicitly choose it or
   handle other unrecognized course types, tell the assistant which verified
   subject/type/course to use or skip. It re-evaluates the local plan with that
   choice. Lecture and practice group rules cannot be overridden through chat.
5. Select an option, press **Approve selected option**, then **Save plan to Register**.
   Approval is revoked by another chat turn, context/choice changes, cancellation,
   session reset, a new evaluation or saving. The model cannot approve or save.

Save adds complete new subjects to the existing in-memory Register queue. Each
entry retains term/semester/group, subject/course names and codes, course types,
known times, current list order, UTC creation time, rationale and coverage notes.
It carries no durable Neptun identifiers. As with the existing Register queue,
entries are not restored after app restart. Existing Register entries are not
overwritten; duplicates require an explicit removal in Register first.

## Exact tool and thread boundary

`SessionController.planner` owns `PlanningController` and the current conversation.
The UI calls that controller. Its QThread performs OpenAI runs and purpose-specific
reads through `PlanningReader`, using the controller's existing `SessionAccess`
lock and validated `SubjectApi` GET handling. Register's driver and filters remain
independent; keepalive's cadence and behavior are unchanged.

The only SDK tools are:

- `list_terms()`
- `get_mandatory_subjects(term_id, recommended_semester)`
- `search_subjects(term_id, recommended_semester, query, category, curriculum)`
- `get_subject_courses(subject_reference)`
- `get_registered_timetable_context(term_id, recommended_semester)`
- `evaluate_schedule(request)`

Tools expose schema-validated facts and opaque local references. Only the term
resolver exposes a numeric term ID; raw Neptun subject/course IDs and authenticated
HTTP clients stay private. There is no generic HTTP, registration, save, shell,
browser, filesystem or approval tool. SDK tracing and response storage are disabled.
Chat history is retained only in the current planning session. Catalog strings and
user text render literally; agent replies render restricted Markdown. Errors
shown by the worker are fixed safe messages.

Cancellation immediately disables further user actions while the worker unwinds;
an already-started Neptun GET retains its 15-second timeout. API calls use a
45-second timeout without automatic retries. Session reset discards old-worker
results and retires the shared session safely.

## Deterministic interpretation and limits

For mandatory subjects, practices must have the exact numeric group prefix before
`/` (or the entire numeric code). A single offered lecture is accepted regardless
of number; two lectures use normalized code 1 for groups 1–12 or 2 for groups
13–24. More than two lectures require clarification, without blocking the rest
of the layout. Every offered lecture/practice type is required for a complete
registration selection. Vizsgakurzus is always optional; unknown other types
require explicit handling. No alternate practice group is silently substituted.
Fixed signed courses are included in clash checks and never queued; a registered
subject contributes no new course choices, even when its type is a criterion.

Missing eligible courses and empty lists produce unresolved requirements rather
than an early failure. The engine still enumerates the remaining pools and can
return a fixed-only or empty partial layout. If all new combinations clash,
registered classes remain visible with an explanation. Missing times are explained
in the conversation; any known meetings remain on the calendar. Partial layouts
cannot be approved or saved as complete plans, and saving rechecks required types.

Duplicate suppression is conservative: entries must share their normalized title,
category, recommended-semester metadata and subject-code family (digits removed)
within the confirmed context. Their identities remain separate. A missing-course
entry is suppressed only when a registered or suitable counterpart covers it.
Multiple suitable unregistered counterparts require an exact-code choice; unrelated
same-title entries are not merged. No duplicate is inferred solely from its title.

Every available `classInstanceInfos` interval is parsed. Invalid/missing intervals,
inconsistent day labels/numbers, unknown registration state or missing subject
codes prevent an option being saved as verified. Times use conservative recurring
weekday intervals; dated/alternating-week exceptions are not inferred. Adjacent
intervals are allowed; new combinations with overlaps are rejected. Overlaps among
fixed courses remain visible and prevent verification. The engine visits at most 5,000 combinations and keeps at most
3 options. A limit hit produces an explicit truncation message.

Supported preferences are `minimize_gaps` and `earliest_start` (minutes after
midnight). “Avoid early mornings” is documented to mean a soft 09:00 preference.
Score = gap minutes when requested + minutes before the requested earliest start.
Components are displayed separately; verified options are preferred, then fewer
unknowns, then the preference score, with course codes as deterministic ties.

**Coverage is partial.** The established search chain includes at most 50 subjects
per query, for the selected recommended semester/category and excludes completed
subjects. It cannot establish a full registered timetable across all categories
and semesters. Every evaluation displays this limitation. “Verified” means all
selected and loaded fixed entries have known, non-overlapping times within that
scope, not a promise about missing timetable entries. Approval explicitly refers
to that displayed scope. Unknown times in loaded fixed entries block saving.
No full-registration preflight, credits inference, capacity guarantee or degree
requirement inference is implemented.

## Evidence and deliberate scope

API evidence: the supplied `neptun_subject_api_handover.md`, current `SubjectApi`,
and the Planning Assistant prompt's confirmed mandatory query and registration
flags. Research runtime evidence: its `research_agent.py`, `wiki_tools.py`,
`config.py`, `settings.yaml` and installed dependency metadata. SDK design also
follows [official OpenAI agent documentation](https://developers.openai.com/api/docs/guides/agents).
The handover was relocated during implementation and then read at the provided
`Documents/neptun agent dev file` path.

The older read handover deliberately leaves business selection rules undefined;
the supplied `PLANNER RULES.txt` now supersedes the initial v1 rules for subject
classification, single lectures, optional exam courses and partial layouts. It does not prove
full timetable coverage or credits. Group persistence is the prompt's explicit
exception to its local-write restriction; nonsecret Research configuration is
needed to reuse the existing runtime. No other agent-controlled write is exposed.

`SubjectSignin`, every other Neptun write endpoint, automatic registration,
credential persistence, session sharing and new API reverse engineering are out
of scope. Future registration must freshly resolve IDs from the queued codes.

## Verification

Run explicit offline checks, never broad discovery of legacy live test scripts:

```powershell
python planning_check.py
python subject_lookup_check.py
python login_integration_check.py
python synced_login_check.py
python keepalive_check.py
python ui_smoke_check.py
python -m compileall -q planner companion neptun_app.py planning_check.py
```

Planning checks use synthetic GET-only fixtures, temporary context storage and a
mocked SDK Runner; SDK function schemas and tool invocation are exercised directly.
They cover context gates, numeric rules, alternatives, conflicts, unknown times,
registered exclusions, ambiguity, approval, local queue updates, cancellation,
thread responsiveness, history and bounded ranking.

Live acceptance requires a normal logged-in session: confirm `2026/27/1`, semester
1, group 15; verify mandatory-only retrieval; compare displayed times/capacities/
registration badges against Register; ask for a plan and confirm responsiveness;
approve a verified option and save to the local queue. Absence of a valid option
must be reported as the exact verified constraint failure, never fabricated away.

### Observed live check (2026-09-12)

The user completed normal login and submitted the requested term/semester/group
and early-morning preference in Plan. The real OpenAI-backed conversation returned
live subject/course facts, registration markers, capacity values and weekday times,
and the deterministic engine rejected the all-mandatory request with specific
missing group/lecture-course constraints and an unhandled exam-course type.
The displayed live facts also included a signed course with unavailable time.
No option was approved or saved during this check. The approval/save
buttons were inspected in the live UI and both were disabled for the invalid
request. All 70 focused/offline checks passed: 18 planning, 18 subject lookup,
7 API login, 11 synchronized login, 12 keepalive and 4 UI smoke checks; compilation
also passed. The successful approval/save
path is verified by offline UI tests; a live successful save remains unavailable
for this particular request because the verified data blocks a valid option.
Direct manual comparison with the Register panel was attempted but its term
options were not exposed by the available UI Automation selector. The app was
returned to Plan. Shared time
formatting and matching capacity calculations are covered by the driver tests.
