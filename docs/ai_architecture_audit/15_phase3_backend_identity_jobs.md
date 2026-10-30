# Phase 3 — backend identity, device pairing, and inert jobs

## Purpose and boundary

Phase 3 proves an optional desktop-to-backend trust boundary without moving AI or university data.
The single Python service identifies an opaque University Copilot user through a revocable device
credential and completes one inert `connection_test` job synchronously. Existing personal desktop
features do not consult this identity and retain their Phase 1/2 provider behavior.

University Copilot identity is deliberately unrelated to Neptun and Moodle identity. The backend
does not import desktop automation and must never receive a university username, password, TOTP
secret, cookie, browser profile, session token, downloaded file, or local browser state.

## Local and future architecture

Local development uses FastAPI, Pydantic, SQLAlchemy 2, Uvicorn, and a file-backed SQLite database.
The desktop backend URL is read from `UNIVERSITY_COPILOT_BACKEND_URL`, defaulting to loopback. The
database URL is read from `UNIVERSITY_COPILOT_DATABASE_URL`. These seams allow a hosted HTTPS service
and PostgreSQL without changing endpoint or desktop-client contracts.

The service is one process. There is no worker, queue, Redis, container orchestration, cloud API,
or provider execution in this phase.

## Data model

- `User`: UUID, optional display label/email, `user` or `admin` role, active/disabled status and
  timestamps. It has no university identifier.
- `Invite`: UUID, intended user, SHA-256 code representation, expiration, revocation/activation
  timestamps, and an optional creator audit label.
- `DeviceSession`: UUID, user, SHA-256 token representation, optional device label, last-seen,
  expiration and revocation timestamps. Multiple devices per user are supported by the schema.
- `Job`: UUID, owning user, type/status/timestamps and JSON result. Phase 3 accepts only
  `connection_test` and never accepts AI text, audio, or files.

UUIDs are stored as portable 36-character values. UTC timestamps, foreign keys, indexed ownership
columns and portable JSON keep the model suitable for PostgreSQL. SQLite creates the initial schema
for local development; Alembic versioned migrations are deferred until hosted schema evolution.

## Activation and authentication

The admin CLI creates a cryptographically random, URL-safe invite containing at least 256 bits of
entropy. The raw code is printed once. Only its SHA-256 representation is stored. Activation rejects
unknown, expired, revoked, consumed, or disabled-user invites, consumes a valid invite, creates a
device session, and returns the raw device token only in that activation response.

Device credentials are opaque random bearer values. Only their SHA-256 representation is retained
server-side. Authentication rejects invalid, expired, revoked-device, and disabled-user states and
updates `last_seen_at`. Opaque credentials were chosen over JWTs for immediate revocation and small
pilot key-management scope.

The desktop stores the token in Windows Credential Manager at
`UniversityCopilot/Backend/DeviceToken`, separate from TOTP, university, and ChatGPT credentials.
The small `BackendClient` owns URL construction, timeouts, bearer injection, JSON validation and
sanitized errors. Requests run on a Qt worker thread in the temporary pilot dialog.

## Endpoints

| Method | Path | Authentication | Result |
|---|---|---|---|
| GET | `/health` | none | service health/version |
| POST | `/activate-device` | one-time invite | device token and user, once |
| GET | `/me` | device bearer | current opaque user |
| POST | `/jobs` | device bearer | completed `connection_test` job |
| GET | `/jobs` | device bearer | current user's jobs |
| GET | `/jobs/{id}` | device bearer | owner job; admins may inspect |

Normal users cannot select an owner or read another user's job. Pilot administration is a local
database CLI: create/list users, create/list/revoke invites, list/revoke devices and disable users.
No admin secret or admin operation is exposed to the desktop.

## Security assumptions

Raw invite and device values are absent from application logs and database rows. Secret lookup uses
fixed-length SHA-256 representations and constant-time comparison is available at the security
boundary. Server authorization derives ownership from the authenticated device. Client errors omit
headers and response bodies. Local HTTP is permitted only on `127.0.0.1`; hosted operation requires
HTTPS. Server-side token hashing protects credentials in a database disclosure, while the token's
high entropy prevents practical offline guessing.

SQLite is appropriate only for this local single-service proof. Before or at cloud pilot deployment,
use PostgreSQL, introduce Alembic migrations, configure managed backups, and test concurrent invite
consumption and revocation. The SQLAlchemy session and configuration boundaries are already shared
across both targets.

## Deferred

- Phase 4: credit balance, append-only ledger, reservations, settlement and admin top-ups.
- Phase 5: backend OpenAI key, AI jobs, metering and provider migration.
- Phase 6: ChatGPT execution through provider contracts.
- Phase 7: hybrid routing and full account/AI UX.
- Phase 8: installer, clean-machine and cloud deployment validation.
- Phase 9: payments, invoicing and automated top-ups.
