# Academic

## Purpose

Academic is the subject-centred read workspace. It joins registered Neptun subjects and Calendar classes with a confirmed Moodle course binding and Moodle assignments.

## Layout

A horizontal splitter has a narrow subject rail and a detail workspace.

Left: term selector, **Refresh subjects**, filter field, subject list, and inventory/coverage status. Right: subject title; binding summary; Moodle candidate selector; **Confirm/Change binding**, **Remove binding**, **Reload Moodle courses**; week label with **Previous week**, **Next week**, **Refresh classes**; classes table; and **Refresh tasks** with tasks table.

Classes columns: Date, Time, Course, Tutor, Location, Status. Tasks columns: Assignment, Opens, Due, Completion. Tables are read-only representations of sanitized models.

## Binding behavior

Unique normalized name matches can bind automatically. Ambiguous/unmatched subjects expose manual course selection for that subject. The store persists a local binding identity so changing live Neptun subject IDs do not strand an otherwise equivalent binding. Users can deliberately change or remove a binding. Materials shares this binding store.

## States

- Subjects: idle, loading, complete, partial/limited, empty, error/session changed.
- Moodle course list: idle/loading/complete/error.
- Binding: unbound, automatic confirmed, user confirmed, unavailable/stale, editing, save error.
- Classes: idle/loading/complete/empty/error; week navigation re-reads Calendar.
- Tasks: idle/loading/complete/empty, unbound, Moodle unauthenticated, bound course unavailable, course list unverified, error.

Neptun and Moodle failures remain independent. Moodle failure does not clear the Neptun session. Reads run off the UI thread and stale generation/revision results are discarded.

## Preservation rules

Keep subject filtering, explicit correction of automatic bindings, independent source status, week navigation, provenance/coverage messaging, and read-only behavior. A redesign may hide binding controls for confident matches, but must expose them for ambiguous, unavailable, or deliberately changed cases.

![Populated synthetic Academic state](screenshots/academic_fixture_populated.png)

