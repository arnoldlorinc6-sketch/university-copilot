# Cross-screen state matrix

## Shared and primary screens

| Area/state | Visible status/output | Enabled next actions | Disabled/locked | Cancel |
|---|---|---|---|---|
| Shell preparing login | Neptun/API overlay stages; independent status bar entries | TOTP only when both Neptun contexts are ready | Copilot surface normally disabled | Retry after eligible failure |
| Shell authenticated | Browser pages or selected Copilot tab; connected statuses | All authorized navigation | None from shell | Per-operation |
| Keepalive login required | Missing API/browser names | Normal login | Start | No |
| Keepalive ready | Both active | Start, duration | Stop | No |
| Keepalive running | Remaining/next refresh/counters | Stop | Start, duration | Yes |
| Keepalive failed/blocked | Failed context and normal-login instruction | Normal login | Restart until login | No |
| Plan awaiting context | Context not confirmed, instructional chat | Load/confirm, send explanatory request | Approve/save | Active request only |
| Plan generating | Existing chat/calendar plus busy state | Cancel | context/send/settings/options | Yes |
| Plan partial result | Explanation, calendar coverage, unresolved items | Revise request/switch options | Approve/save | No |
| Plan complete result | A/B/C calendar and explanation | Select, approve | Save until approved | No |
| Plan approved | Exact candidate remains selected | Save to Register | Approval revoked on relevant change | No |
| Register draft | Search/results/queue/time | Search, edit queue, preflight if eligible | Arm | No |
| Register preflight | Resolving exact queue | Wait | Queue/time and arm effectively unavailable | Worker cancellation via invalidation/close |
| Register blocked | Modeless blocking report | Fix queue/time and re-review | Arm | No |
| Register reviewed | Modeless review/warnings | Open authorization dialog and arm | Writes have not occurred | No |
| Register armed | Countdown/status | Disarm | Queue and time locked | Yes |
| Register executing | Progress/result notice | Wait | Queue/time/disarm | Close coordinates worker; no retry |
| Register complete/stopped | Per-subject modeless result dialog | Inspect Neptun; edit/review anew | Old review consumed | No |
| Academic loading | Section-specific loading text | Unrelated stable controls where safe | Current read controls | Session change invalidates |
| Academic unbound | Binding explanation/candidates | Confirm binding/reload | Tasks unavailable | No |
| Academic bound | Binding name, classes/tasks | Change/remove; week/refresh | None except busy read | No explicit button |
| Academic source error | Source-specific sanitized message | Retry/reload/sign in | Dependent section | No explicit button |

## Materials detailed matrix

| State | What is shown | Main next action | Disabled controls | Cancellation |
|---|---|---|---|---|
| No subject selected | “Load registered subjects to begin” or inventory error | Load subjects | Search/retrieve/open | No |
| Subject selected, binding unresolved | Manual binding controls or Academic instruction | Choose/reload/confirm binding | Search | No |
| No date/topic target | Date range status | Load range or choose topic/week | Search | Current range read can be cancelled through service |
| Ready target | Binding/range summary | Search metadata | Retrieve until results | No |
| Searching | “Inspecting Moodle metadata; no media download…” | Wait | selectors/search/retrieve | Yes |
| No materials found | Slides/Recording independent empty states | Change target or search again | Retrieve without candidate | No |
| Slides only | Slides candidate/evidence | Retrieve slide | Recording absent | No |
| Recording only | Recording candidate/evidence | Retrieve recording | Slides absent | No |
| Both available | Two candidate selectors/evidence | Retrieve either/both | None except unsupported candidates | No |
| Existing local match | “Already downloaded”; files restored | Open/reveal or Retrieve | None | Replacement prompt on Retrieve |
| Retrieving | Resolving/downloading/encoding progress | Wait | selectors/search/retrieve | Yes |
| Local artifacts ready | Every file/chunk and durations | Open/reveal; use defaults for notes | Open until list selection | No |
| Manual PDF override | Full chosen path | Choose audio/Transcribe/reset | None unless busy | No |
| Manual audio override | All selected filenames | Choose PDF/Transcribe/reset | None unless busy | No |
| Ready to transcribe | Valid PDF + ≥1 audio | Transcribe | Open annotated PDF until result | No pipeline cancel control is currently exposed |
| ChatGPT auth required | Sanitized auth-required status; Connect button | Connect ChatGPT | Transcribe while auth worker busy | No visible auth cancel |
| Preparing/transcribing/aligning/visual checking/extracting/annotating | Stage label, indeterminate progress; cache annotation where available | Wait | file controls/reset/Transcribe | No visible pipeline cancel button |
| Stage-specific failure | “<stage> failed: <sanitized message>” | Correct input/auth and retry | Open output unless old valid output retained (normally cleared at start) | No |
| Complete | “Annotated notes available” + path | Open annotated PDF | Connect hidden | No |

“Cached” is an annotation on a processing stage, not a separate stable mode. Materials can have partial acquisition: one component may be ready while the other failed/cancelled.

