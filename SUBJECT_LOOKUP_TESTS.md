# Live subject lookup: manual verification

This Register milestone sends **read-only GET requests only** through the already
authenticated API session. It has no registration, preflight, refresh, or other
POST/write path. The existing login flow still performs its normal authentication.

## Run

1. Restart with `python neptun_app.py`. Complete the existing joint login, then
   open **Copilot → Register** promptly while the API session is valid.
2. Confirm the loading message changes to a request to choose a term and category.
   Dropdown labels must come from Neptun; neither is selected automatically.
   Choose your intended future term from the returned terms, and **Mintatantervi**.
   Confirm no curriculum or subject-group selector is shown for this category.
3. Enter a known subject name (for example `Elsősegély`, if offered in that term)
   or its known subject code. Optionally enter its recommended semester. Click
   **Search subjects**. Confirm subject cards show names and codes, without credits
   or internal IDs. Duplicate names must remain separate cards. Search a nonsense
   name and confirm the empty-result message. A 50-row result advises narrowing
   the query; this milestone uses the handover's first 50-row search window.
4. Switch category to **Egyéb szabadon választható**. Confirm curriculum options
   load for that term. One option is selected automatically; multiple options
   require your choice before Search enables. Zero options must prevent searching
   and show an explanation. This is a shared elective pool, not two inferred pools.
5. Search again, then click **Show courses** on the desired subject. Confirm a
   loading state followed by cards grouped under Neptun's original course type
   labels. Check course code, instructor/language, capacity, enrolled count,
   computed free places and any availability warnings against Neptun. Missing or
   invalid timetable data must say **Time not available** only if no valid intervals
   remain. Confirm every valid interval is displayed Monday–Sunday, then by start
   time (end time breaks ties), using
   `dayOfWeekText` or the Hungarian weekday mapped from `dayOfWeek` (1–7), with
   `startTime` and `endTime`. For the diagnostic subject, check `14/1` shows
   **Kedd 08:00–10:15** and `16/1` shows **Kedd 13:00–15:15**. Collapse and reopen
   the subject to confirm its loaded cards are retained. Open a different subject:
   all other course panels should collapse, and the clicked subject should stay
   at the same visible position instead of jumping to the top of the results.
6. Confirm Elmélet appears first and course codes sort numerically within each
   type (including `14/2` before `14/10`). Check a course, including a full course
   if available. Its checkbox must remain selected, but the subject must enter
   the plan only after at least one course from each available Elmélet and Gyakorlat
   type is selected (both if both are offered, otherwise the one offered).
   Vizsgakurzus and other course types are optional and must not block completion.
   This is the user's local completion rule, not inferred server validation.
   All selected courses must appear together as one subject entry. Add a second
   complete subject, move it up/down, and remove it as a unit. Unchecking the last
   selection of a required type must remove that subject from the plan while
   retaining its other checked courses. Search again and confirm partial and
   complete selections remain. The plan is in memory, not saved enrollment.
7. Switch tabs and return. Cached catalogue metadata should be reused. After a
   new API session, catalogue metadata must load again. If access has expired,
   expect a safe sign-in/access error; no automatic refresh or write is attempted.
8. Resize the app. Confirm results scroll, the plan remains usable, and course
   controls are disabled while their catalogue request is pending. Try a read
   with the network unavailable: the UI should remain responsive and show a safe
   error instead of a raw response. Restore connectivity and retry.

## Offline verification and request boundary

### Already-registered badges and local safeguard

Search a subject that Neptun reports as already registered. Its subject card should
show a compact green **Felvéve** badge at the upper right. Expand it: the courses
remain inspectable, but all their selection checkboxes are disabled with
**A tárgy már fel van véve.** beneath them. Each course reported as signed has its
own **Felvéve** badge, independent of the subject badge; unsigned courses have none.
Non-registered subjects keep normal selection behavior, even if a course is signed.

If a fresh search shows an existing local-plan subject is registered, its entry
and selected courses remain visible with **No longer eligible for execution**.
Remove stays available for an explicit local removal. Repeat a search to check
that badges reflect fresh returned flags. The offline checks also invoke the
add handler directly with registered and stale selections to verify rejection.

This change is read-only, with a local safeguard only. It uses `isRegistered` and
`isSigned`; scheduled IDs and waiting-list state do not determine these badges.
Live badge verification must be performed in the authenticated app; automated
verification uses synthetic API responses.

```powershell
python -m compileall -q companion neptun_app.py subject_lookup_check.py
python subject_lookup_check.py
python ui_smoke_check.py
python login_integration_check.py
python synced_login_check.py
```

`subject_lookup_check.py` uses synthetic sessions with only a `get()` method,
rejects live Python socket connections, and checks exact query parameters,
session-level SystemParameters caching, session reset during a read, ID-free
display models, curriculum choice, all reliable timetable intervals and local
plan actions issuing zero requests. No live subject lookup was performed during
implementation; the authenticated manual steps above remain to be verified.

The production read endpoints are Terms, SubjectTypes, SystemParameters,
Curriculum, SchedulableSubjects and GetSubjectsCourses. SubjectGroup is available
as optional internal metadata only and is not called by the standard UI flow.
SystemParameters is retained privately without enforcing its policies.

Source interpretation: the compact API handover defines this milestone; v0.4
confirms `data` arrays and exact read parameters; the validated course-time capture
supplies weekday/time fields, and v0.5 supplies human-plan semantics. The historical transcript and prototype
write/refresh/preflight paths are reference material, not enabled functionality.
