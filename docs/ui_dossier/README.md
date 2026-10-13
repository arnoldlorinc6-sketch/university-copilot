# University Copilot UI current-state dossier

This package describes the desktop UI as implemented on 2026-10-12. It is a handoff for design work, not a redesign specification. Statements are grounded in the PySide6 views, controllers, models, workers, and focused offline checks in this repository.

## Contents

1. [Product overview](01_product_overview.md)
2. [Navigation and shell](02_navigation_and_shell.md)
3. [Keepalive](03_keepalive.md)
4. [Plan](04_plan.md)
5. [Register](05_register.md)
6. [Academic](06_academic.md)
7. [Materials](07_materials.md)
8. [State matrix](08_state_matrix.md)
9. [Component inventory](09_component_inventory.md)
10. [Interaction flows](10_interaction_flows.md)
11. [Technical constraints](11_technical_constraints.md)
12. [Design preservation rules](12_design_preservation_rules.md)
13. [Known UI pain points](13_known_ui_pain_points.md)
14. [Redesign opportunities](14_redesign_opportunities.md)
15. [Fidelity checklist](15_fidelity_checklist.md)

## Evidence inspected

- Shell and views: `companion/window.py`, `session_view.py`, `plan_view.py`, `register_view.py`, `registration_panel.py`, `academic_view.py`, `materials_view.py`, browser views and login overlay.
- State/behavior: Keepalive, planning, registration, Academic, Materials, Moodle, authentication, and lecture-note controllers/services.
- Contracts: planner, Academic, Materials, and lecture-note models.
- Checks: `ui_smoke_check.py`, `keepalive_check.py`, `planning_check.py`, `registration_check.py`, `academic_check.py`, `materials_check.py`, `materials_disambiguation_check.py`, and `materials_lecture_notes_check.py`.

## Screenshots

- [Populated Plan fixture](screenshots/plan_fixture_populated.png)
- [Populated Academic fixture](screenshots/academic_fixture_populated.png)

Both are synthetic/offline fixture views and contain no credentials. Current-state headless captures for the other screens were rejected because the runner substituted unreadable glyphs. No live login, registration, download, paid model call, or consequential action was triggered for this dossier. Therefore there are no trustworthy current screenshots of Keepalive running, Register review/armed/result dialogs, Materials results/local files/note processing, the browser surfaces, or error states.

## Reading conventions

- **Hard requirement** means security, product authorization, data-integrity, or tested workflow behavior.
- **Implementation detail** describes the current Qt structure and can be redesigned if behavior survives.
- **Potentially redesignable** identifies presentation or navigation choices without a known product mandate.
- “Automatic” never implies shared Neptun/Moodle sessions. Their browser profiles and backend sessions remain independent.

## Recorded ambiguities and scope boundaries

- Register supports both the ordinary in-app scheduler labels and persistent-preset labels; the active controller determines which variant is visible. A redesign must account for both until product scope chooses one.
- Keepalive's Timed session controls are visible but explicitly nonfunctional. The dossier records them as a product gap, not a usable workflow.
- Materials permits “All lectures this week” as well as a specific Calendar occurrence. Candidate/date precision therefore depends on the selected scope and available Moodle evidence.
- The lecture-note worker supports interruption during application shutdown, but the current Materials UI exposes no pipeline Cancel button. This is documented as current behavior rather than a preservation requirement.
- Existing fixture screenshots demonstrate populated Plan and Academic layouts. They are not evidence for every failure, loading, or live-authentication state.
