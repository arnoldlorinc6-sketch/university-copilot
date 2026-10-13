# Design-relevant technical constraints

| Constraint | Classification | Design implication |
|---|---|---|
| PySide6/Qt desktop application on Windows | Hard platform constraint | Designs must map to Qt widgets/layouts, desktop focus/keyboard/file dialogs, and native windows. |
| Three persistent `QStackedWidget` surfaces | Current implementation supporting a product requirement | Navigation can change visually, but switching must not reload/recreate browser/page/profile instances. |
| Separate Neptun/Moodle WebEngine profiles and backend sessions | Hard security requirement | Never imply shared login state or offer token/cookie transfer. |
| Credentials/tokens/raw auth bodies absent from UI/signals/logs | Hard security requirement | Error and status designs consume sanitized codes/messages only. |
| Controller/view boundaries | Strong current architecture | Views render DTO/state and call controller actions; avoid designs requiring UI-owned network logic. |
| Network/API/model work on `QThread` workers | Hard responsiveness requirement | Every long action needs durable busy/progress/cancel/error treatment without blocking the event loop. |
| Generation/revision checks discard stale results | Hard data-integrity behavior | Selection changes may cancel/invalidate work; UI should explain this without showing stale content. |
| Explicit registration authorization | Hard product/safety requirement | A fresh exact review and separate human confirmation cannot be collapsed into a background action. |
| Local filesystem and OS file pickers | Hard capability, presentation redesignable | Paths can be summarized, but choose/open/reveal and missing-file handling remain. |
| Standalone `lecture_note_pipeline` | Hard architecture boundary | The UI supplies paths/output and receives stages/results; it should not depend on pipeline internals or secrets. |
| Pipeline caching/fingerprints | Hard efficiency behavior | Reused stages must remain understandable and retry must not imply everything restarts. |
| Annotated PDF is a new file | Hard integrity requirement | Never present annotation as editing/overwriting the source deck. |
| Materials component publication is independent | Hard resilience behavior | Slides may be available when audio fails/cancels; design partial success explicitly. |
| Global Qt stylesheet and standard widgets | Current implementation detail | A component system can replace current equal-weight styling. |
| 1180×780 default, 700×640 minimum | Current implementation constraint | Key actions/status must work at minimum size; Materials already scrolls. |
| Timed Keepalive UI is unimplemented preview | Current product gap | Do not design it as available unless implementation scope changes. |
| Moodle assignments shortcut/dialog | Current secondary route | Can be integrated elsewhere, but read-only access should remain discoverable. |

