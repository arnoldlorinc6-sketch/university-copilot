# Design preservation rules

1. Preserve Neptun, Moodle, and Copilot as switchable persistent surfaces; never recreate their browser state on ordinary navigation.
2. Preserve independent Neptun API/browser and Moodle backend/browser authentication states.
3. Show no credentials, cookies, tokens, SAML values, authenticated HTML, raw response bodies, or secret-bearing paths/messages.
4. Keep long network, registration, acquisition, and model work off the Qt UI thread.
5. Keep cancellation/invalidation scoped to the operation that owns it; Materials cancellation must not cancel unrelated Moodle reads.
6. Never perform consequential Neptun registration without a successful fresh review of the exact queue/time and explicit human authorization.
7. Queue or time changes revoke registration authorization; session loss disarms it.
8. Keep stop-on-first-error, no automatic retry, no rollback, and partial-success visibility for registration.
9. Plan approval remains distinct from saving to Register; saving remains local only.
10. Academic automatic binding occurs only for unambiguous resolution; manual correction remains available for ambiguous/unavailable/wrong matches.
11. Materials metadata search remains separate from download.
12. Re-downloading existing components asks whether to replace; Cancel performs no retrieval.
13. Keep slides and recordings independently selectable/downloadable and show partial acquisition.
14. Validate an artifact before Open/Reveal.
15. Keep local PDF override and multi-file audio override independent.
16. Select every downloaded audio part as the default set and show all parts to the user.
17. One combined reset restores both downloaded PDF and audio defaults.
18. Lecture-note processing remains nonblocking and blocks duplicate starts.
19. Preserve stage-specific progress/failure, auth-required recovery, and valid cache reuse.
20. Never overwrite source PDF/audio; generated annotated PDF has its own path and action.
21. Every current successful workflow must remain possible after layout changes, including keyboard-accessible controls and Windows file dialogs.

