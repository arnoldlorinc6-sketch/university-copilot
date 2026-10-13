# Component inventory

| Component | Used in | Current behavior/style | Preserve as product concept? |
|---|---|---|---|
| Floating surface switcher | Shell | Three checkable buttons centred over every surface | Yes: persistent three-surface navigation; presentation may change |
| Native tab bar | Copilot | Five equal tabs | Yes: access to all five areas; grouping is redesignable |
| Global status bar | Shell | Neptun/API and Moodle connection text | Yes: independent source status; placement redesignable |
| Login overlay | Neptun | Status, six-digit masked TOTP, retry | Yes: single coordinated TOTP gate and sanitized states |
| Primary/secondary buttons | Everywhere | Most buttons share equal visual weight | Concepts yes; hierarchy should improve |
| Cancel/Stop/Disarm | Long operations | Text buttons with state-dependent enablement | Yes; distinguish immediate cancel from authorization revocation |
| Combo selector | All tabs | White bordered field; often long content | Yes; requires truncation/tooltips/search strategy |
| Status label | All tabs | Plain wrapped text near controls | Yes; standardize severity and persistence |
| Splitter | Plan/Register/Academic | User-resizable two-pane layout | Useful current behavior, not a hard visual form |
| Markdown conversation | Plan | Trusted assistant markdown; user text literal; external resources/links blocked | Yes |
| Week calendar | Plan | Seven-day grid, A/B/C, blocks and hover detail | Yes |
| Expandable subject card | Register | One expanded subject at a time, course-type groups | Yes, implementation can change |
| Registered badge | Register | Green badge on subject/course | Yes |
| Queue list/reorder controls | Register | Ordered list with Remove/Move | Yes |
| Authorization dialog | Register | Modal exact-plan/time confirmation | Hard requirement |
| Result/review dialog | Register | Modeless text report | Result access yes; component may improve |
| Subject rail/filter | Academic | Term + searchable list | Yes |
| Data table | Academic | Classes/tasks read-only tables | Yes; responsive alternative possible |
| Conditional binding editor | Academic/Materials | Hidden for confident match, shown for ambiguity/change/error | Yes |
| Date/week/occurrence picker | Materials | Term-derived weeks and Calendar occurrences | Yes |
| Result card pair | Materials | Slides and Recording side by side | Yes as independent components; layout redesignable |
| Evidence text | Materials | Owning container, match reason, dates | Preserve access; can be progressively disclosed |
| Artifact list | Materials | Files/chunks and durations | Yes |
| PDF path selector | Materials notes | Read-only full path plus file picker | Override capability yes; raw path presentation redesignable |
| Multi-file audio selector | Materials notes | Compact list, tooltips, multi-file picker | Hard workflow requirement |
| Combined reset | Materials notes | Restores PDF and audio defaults together | Hard workflow requirement |
| Indeterminate progress | Materials notes | Spinner-like progress bar plus stage text | Yes; richer stage indicator possible |
| Open/reveal output row | Materials | Local OS actions after validation | Yes |
| Empty state | All tabs | Usually plain label inside otherwise empty container | Yes; visual treatment should improve |

