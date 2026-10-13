# Known UI pain points

## A. Objectively observable implementation issues

- Most buttons use the same style and width regardless of primary, secondary, destructive, cancel, or consequential role.
- Status is implemented as many plain labels with no common severity icon, color, timestamp, or location.
- Keepalive exposes a full Timed session form and disabled Schedule button for functionality explicitly described as unimplemented.
- Plan has context controls, conversation, calendar, prompt, approval, save, and settings on one level; approval state is indicated mainly by button enablement.
- Register combines discovery/selection and high-consequence scheduling in one dense split view.
- Academic binding controls occupy permanent vertical space even though confident automatic binding is the common path; some correction access is in a context menu.
- Materials presents selection, binding, range provenance, search, candidate evidence, retrieval, local files, and note processing in one long scroll.
- Materials shows a full filesystem path in the PDF field and again in completion status.
- The note audio list is capped at 76 px, so multipart recordings require internal scrolling.
- Materials pipeline has no visible cancellation control even though the worker supports interruption during close; acquisition does have Cancel.
- Progress representations are inconsistent: plain text for acquisition, indeterminate bar for notes, countdown text for registration/keepalive.
- Empty tables/lists are largely blank rectangles plus nearby text.
- Some secondary actions are hidden in context menus (**Change linked Moodle course…**, assignment inspection).
- Mixed terminology appears: “API agent”, “Embedded Neptun”, “backend”, “binding”, “metadata”, “artifact”, “candidate”, and “local snapshot”.

## B. Likely usability issues supported by layout/behavior

- The user must understand phase boundaries from control enablement rather than an explicit step model.
- Long Moodle course names, paths, evidence, and status lines compete for horizontal space.
- Materials search results and downloaded-output list can be spatially far from the lecture-note inputs that consume them.
- Register's required-type completion rule is explained in status text after expansion rather than as a persistent selection checklist.
- Modeless registration dialogs can outlive focus changes and may compete with the main status label.
- Plan A/B/C comparison is easy visually, but the distinction between “selected”, “verified”, “approved”, and “saved” is subtle.
- Academic displays two source systems in one detail area without a consistent source badge/status pattern.
- Vertical scrolling added to Materials solves clipping but makes current stage and primary action nonpersistent.

## C. Subjective aesthetic issues

- The pale grey/blue system is coherent but low-contrast and visually flat.
- Large blank tables/lists and uniform bordered rectangles dominate several idle states.
- Spacing and group hierarchy vary by screen because each uses ad hoc layouts.
- The floating surface navigation is functional but visually detached from both browser chrome and the Copilot title/tab hierarchy.

