# Approved UI implementation map

The redesign keeps the existing controllers and public view attributes intact. Only the native Qt presentation layer changes.

| Area | Existing behavior source | Presentation work |
| --- | --- | --- |
| Global shell | `companion/window.py` persistent `QStackedWidget` surfaces | Fixed header, readiness pills, collapsible Copilot sidebar, hidden compatibility tab bar |
| Theme | `companion/style.py` | Central palette, cards, field/button roles, banners, sidebar states |
| Keepalive | `companion/session_view.py`, existing keepalive controller signals | Connection banner, Session/Live status cards, timed preview card |
| Academic | `companion/academic_view.py`, `AcademicService` | Subject card, independent Neptun/Moodle cards, compact binding banner/editor |
| Plan | `companion/plan_view.py`, `companion/week_calendar.py` | Context card, assistant/calendar cards, Monday-Friday calendar, action footer |
| Register | `companion/register_view.py`, `companion/registration_panel.py` | Search and queue cards side by side, review/schedule card below, outer scrolling |
| Materials | `companion/materials_view.py`, `MaterialsService` | Find/Retrieved/Create cards, subject-week-exact-lecture selectors, existing retrieval/note controls |

The redesign does not move network work into views, change authentication ownership, alter registration confirmation, or modify lecture-note processing.
