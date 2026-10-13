# Designer fidelity checklist

## Shell and authentication

- [ ] Neptun is the startup surface.
- [ ] Neptun, Moodle, and Copilot switch without reloading/recreating existing surfaces.
- [ ] Five Copilot areas remain reachable.
- [ ] Independent Neptun/API and Moodle browser/backend states are representable.
- [ ] Coordinated TOTP waits for both Neptun contexts and exposes no credentials/secrets.
- [ ] Minimum-window layouts remain usable.

## Keepalive and Plan

- [ ] Keepalive cannot start until both Neptun sessions are authenticated.
- [ ] Remaining time, next refresh, per-context outcomes, counters, stop, and blocked failure are clear.
- [ ] Unimplemented timed login is not presented as functional.
- [ ] Plan context, conversation, A/B/C calendar, unresolved coverage, selection, approval, and local save are distinct.
- [ ] Context/candidate changes revoke approval.

## Register

- [ ] Subject search, course-type completion, ordered queue, and reorder/remove remain possible.
- [ ] Required Elmélet/Gyakorlat and optional Vizsgakurzus behavior is represented.
- [ ] Preflight is visibly read-only.
- [ ] Exact queue/time/warnings receive a separate human authorization gate.
- [ ] Armed countdown, disarm, lock, execution, partial success, stop-on-error, and results are represented.
- [ ] Persistent-preset wake/relaunch states are covered if that mode remains exposed.

## Academic

- [ ] Subject inventory/filter/term and week navigation remain.
- [ ] Classes and tasks show independent Neptun/Moodle states.
- [ ] Automatic binding is quiet when confident; manual correction exists when needed.
- [ ] Empty, partial, unavailable, stale, and error bindings have designs.

## Materials retrieval

- [ ] Subject, week/topic, and specific occurrence choices remain.
- [ ] Metadata search is visibly separate from retrieval.
- [ ] Slides and recording can independently be missing/found/unsupported/downloaded.
- [ ] Candidate evidence remains accessible.
- [ ] Existing-file Yes/No/Cancel replacement decision is preserved.
- [ ] Retrieval progress, cancellation, partial success, files, Open, and Reveal are represented.
- [ ] Long filenames and paths truncate safely with full details available.

## Lecture notes

- [ ] Downloaded PDF and every downloaded audio part are visible defaults.
- [ ] Manual PDF and multi-audio overrides remain independent.
- [ ] One combined reset restores both default sets.
- [ ] Invalid/missing/duplicate inputs are actionable.
- [ ] Preparing, transcription, alignment, visual ambiguity check, note extraction, annotation, cached use, auth required, stage failure, and completion are represented.
- [ ] Long-running work is visibly nonblocking; the absence/presence of cancellation is truthful.
- [ ] Source files remain accessible and are never overwritten.
- [ ] Annotated PDF path/output and Open action remain available.

## Final regression questions

- [ ] Can every currently successful workflow still be completed?
- [ ] Are primary actions obvious without hiding corrective actions?
- [ ] Are loading, empty, partial, warning, error, success, and stale-session states distinct?
- [ ] Are consequential actions more prominent and more strongly gated than harmless reads?
- [ ] Does no design imply shared cookies/tokens/sessions or expose secret material?

