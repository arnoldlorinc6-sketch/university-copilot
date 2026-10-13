# Navigation and shell

## Structure

`MainWindow` is a 1180×780 default, 700×640 minimum `QMainWindow`. A full-area `QStackedWidget` owns three persistent surfaces:

1. Neptun browser (startup surface)
2. Moodle browser
3. Copilot native workspace

A compact Neptun/Moodle/Copilot button group floats at the top centre above the current surface. Switching changes only the stack index; it does not recreate browser views, pages, profiles, controllers, or native tabs. The selected surface button receives a teal checked style.

The Copilot workspace has a title, **Return to Neptun**, and a five-tab `QTabWidget`: Keepalive, Plan, Register, Academic, Materials. Academic and Materials activate lazy reads when first entered. Tab widget instances persist while switching.

## Authentication and status

- Neptun is initially visible while Neptun/API and Moodle browser/backend authentication begin independently.
- A Neptun overlay waits until both Neptun contexts reach TOTP, accepts one six-digit code, and submits it to both. It exposes sanitized stages and independent statuses.
- Moodle browser/backend states are shown in the status bar when disconnected or partial. The Moodle page handles normal interactive security steps if automation cannot complete them.
- The status bar shows Neptun/API status on the left and Moodle status as a permanent item.
- Copilot is initially disabled until coordinated Neptun login succeeds, except when a registration preset requires attention.

## Browser persistence and isolation

Neptun and Moodle are separate views with separate profiles. Surface switches preserve current pages. Backend sessions are also independent. No cookies, local storage, tokens, assertions, or Requests sessions are copied between systems or between Requests and WebEngine contexts.

## Shared visual system

The app uses Qt Fusion with Segoe UI 10pt, a pale grey background, teal accents, light blue-grey buttons, rounded fields/group boxes, and white selected tabs. Styling is global and shallow; per-screen hierarchy mostly comes from layout position and group-box borders.

## Responsive behavior

Qt layouts and splitters stretch content, and the surface navigation recentres on resize. Plan and Register use resizable splitters. Materials alone wraps the full content in a vertical/horizontal scroll area. Other tabs can become dense near the 700×640 minimum.

## Additional route

**Inspect Moodle assignments (read only)** is available through `Ctrl+Shift+M` and the Moodle surface button's context menu. It opens a separate dialog; it is not one of the five primary tabs.

