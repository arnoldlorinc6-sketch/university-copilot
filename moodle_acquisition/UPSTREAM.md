# Supplied acquisition package

Copied on 2026-09-21 from the user-confirmed extracted directory:

`C:\Users\arnol\Documents\moodle-automation\moodle_acquisition`

The originally supplied ZIP path was absent. All 14 Python source files were
copied byte-for-byte. `UPSTREAM_SHA256.json` records their hashes. No `.env`,
downloads, caches, session files or diagnostic wrappers were copied.

The shell milestone did not invoke this code. The subsequent Moodle backend
authentication milestone now calls `MoodleClient.connect()` and `list_courses()`
inside a dedicated host worker. The parallel authentication milestone adds only
an optional credential snapshot argument in `auth.py` and `client.py`, extracts
the existing environment loader, and drops local credential references after use.
The tested SAML request sequence is unchanged; no-argument callers still load
their own configuration. At that milestone the other 12 source files remained byte-for-byte unchanged.
`UPSTREAM_SHA256.json` preserves the original hashes; `HOST_PATCH_SHA256.json`
records explicitly scoped host patches. The shell check verifies them.
The browser has no Requests session and does not receive a backend or Neptun
session. At that milestone download, media, lecture and bundle operations were not exposed by the host.

The source project's acquisition dependencies are `requests>=2.31,<3`,
`beautifulsoup4>=4.12,<5`, and `python-dotenv>=1,<2`; media features have additional
optional requirements in that project. Beautiful Soup is now declared in the host
requirements and installed for backend authentication/discovery; Requests and
dotenv were already host dependencies. The browser uses the host's existing PySide6.

The four supplied synthetic test files were copied unchanged to
`moodle_acquisition_tests/`. Run them through `moodle_package_check.py`, which
blocks live Python socket connections and real dotenv reads. No source-project
credentials, downloads or caches were copied.

The 2026-09-27 assignment-reader milestone adds host-authored `assignments.py`
and `assignment_transport.py`, tracked separately in `HOST_ADDITIONS_SHA256.json`.
The original upstream manifest remains unchanged. `client.py` additionally accepts
an optional read transport for its existing Tiles fragment payload; legacy callers
keep their existing behavior. Its updated hash is in `HOST_PATCH_SHA256.json`.
The host also adds `moodle_acquisition_tests/test_assignments.py` to the explicit
offline runner. The four supplied test files remain unchanged. Assignment dates
use the separately declared `tzdata` dependency; lecture-date inference is untouched.

The 2026-09-29 Materials milestone adds optional host-only hooks to two upstream
helpers, also recorded in `HOST_PATCH_SHA256.json`: `download.py` gains cancellation,
numeric progress, byte limits and guarded redirects; `kaltura.py` gains an optional
cancellation callback during existing manifest capture. Existing defaults, SAML,
Kaltura protocol handling and standalone bundle/audio policies are preserved.
The new `materials/` host package composes these primitives into independently
optional slide/recording acquisition and consecutive 900-second MP3 chunks.
No original upstream hashes or supplied acquisition test files were altered.
