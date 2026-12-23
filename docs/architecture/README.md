# FinSight AI architecture and compatibility

**Scope:** this page describes the implementation currently in the repository, not the full target system in the SRS or technical design. Source references are read-only: `Dcos/FinSight_Software Requirements Specification (SRS).pdf`, `Dcos/FinSight_AI_Technical_Design_and_Implementation_Plan.pdf`, `Dcos/FinSight_AI_Database_Schema_and_ERD_Reference.pdf`, and the FIN-78 entry in the detailed backlog.

## Current status

The [integration review](../release/phase-8-readiness.md) describes dashboard workspace selection, access changes and the isolated PostgreSQL recovery drill.

| Area | Implemented now | Planned or not implemented |
|---|---|---|
| Web | Next.js dashboard, account settings, workspace management and administrator controls, local research and market explorer | Broader research and analytics coverage |
| API | FastAPI identity, MFA, invitations, recovery, credentials, privacy review, membership, settings, diagnostics and probes | Wider target catalog |
| Data | PostgreSQL identity, settings, role, audit, request, execution and attempt records, synthetic market snapshots and optional pgvector | Licensed market history |
| Operations | Checksummed migrations, diagnostic worker, isolated local checks, CI and release packaging | Hosted rollout and managed retention |
| Integrations | OpenBao adapter, SMTP and private mailbox, Ollama discovery and local document embeddings | Real service commissioning and external market feeds |

See the [Sprint 1 API and permissions](sprint-1-api.md) and [runtime decisions](adr/0006-sprint-one-runtime.md). Release 1 excludes order execution.

## Runtime and repository boundaries

- `apps/web/`: Next.js/React presentation. `app/page.js` loads runtime configuration, calls the API, and renders sign-in/session state. The browser is not an authorization boundary.
- `apps/api/app/`: FastAPI application and small auth/database modules. `main.py` validates requests, checks request origin, sets/clears cookies, and uses the identity service logic; `auth.py` hashes passwords and creates/digests opaque tokens; `database.py` connects to PostgreSQL.
- `apps/api/migrations/`: versioned PostgreSQL DDL. `0001_auth_identity.sql` creates the current `roles`, `users`, and `auth_sessions` subset. It is intended for a new development/test database and is not a general migration runner or the supplied full target schema.
- `apps/api/tests/` and `apps/web/tests/`: backend unit/integration, Playwright interaction, and live browser smoke tests. Integration and live smoke require disposable PostgreSQL with every application migration applied.
- `.github/workflows/ci.yml`: frontend lock/install/build and UI tests; backend locked install, migration, compile, unit/integration tests and coverage; browser smoke; hygiene and dependency security; release packaging after prerequisites pass; a stable aggregate required check fails when any prerequisite job fails, is cancelled, or is skipped.
- `scripts/`: release packaging and live browser smoke support. `docs/release/RELEASE_README.md` describes the artifact and deployment prerequisite/rollback procedure.

The API remains one FastAPI process. Run the PostgreSQL diagnostics and scheduled scan worker separately with `python -m app.operations --watch` from apps/api.

## Request and authentication flow

1. The browser requests `GET /api/runtime-config` from Next.js. The server reads `API_BASE_URL`, validates that it is an HTTP(S) origin without credentials/path/query/fragment, and returns the origin.
2. The browser calls `GET /auth/me` with credentials to restore a session. FastAPI hashes the cookie token and queries PostgreSQL for a live session and active user.
3. Sign-in sends email/password to `POST /auth/login`. The server verifies the Argon2 password hash (or a dummy hash for an unknown/unusable account), returns a challenge for accounts requiring MFA and waits for successful verification via `POST /auth/mfa/verify` before issuing a session. For each issued session it stores only a SHA-256 digest of a newly generated opaque token in `auth_sessions`, and sets the browser cookie.
4. Sign-out calls `POST /auth/logout`; the backend revokes a matching active session and clears the cookie. Authorization for future protected endpoints must be enforced by the backend, not inferred from web UI state.

Cookie name is `finsight_session`; attributes are `HttpOnly`, `SameSite=Lax`, `Path=/`, a max age from `SESSION_TTL_MINUTES`, and `Secure` according to `COOKIE_SECURE` (defaults to true when `APP_ENV=production`, otherwise false). Configure `WEB_ORIGIN` to the exact trusted frontend origin. CORS currently allows that origin, credentials, GET/POST/PATCH/DELETE, `Content-Type`, `X-Correlation-ID`, `X-Request-ID` `X-Step-Up-Code` and `Idempotency-Key`. Browsers can read the returned `X-Correlation-ID` and `X-Request-ID`.

## Sign-in HTTP contracts

JSON error bodies from FastAPI use `{"detail": ...}`. Pydantic validation errors use FastAPI's structured `detail` array. Do not expose raw exceptions or database details.

| Method and path | Auth | Request | Success | Relevant errors |
|---|---|---|---|---|
| `GET /api/runtime-config` (Next.js) | No | None | `200 {"apiBaseUrl":"https://api.example.test"}` (shape example) | `503 {"detail":"API_BASE_URL is not configured."}`; `500 {"detail":"API_BASE_URL is invalid."}` |
| `POST /auth/login` | No; valid allowed `Origin` if supplied | `{ "email": "analyst@example.test", "password": "…" }`; email validated, password length 1–1024 | `200 {"user_id":"<uuid>","email":"analyst@example.test","display_name":"Analyst"}` plus session cookie, or a challenge with `mfa_required`, `challenge_token` and `expires_at` | `401 {"detail":"Email or password is incorrect."}` for unknown/incorrect credentials; `403` disallowed origin; `422` invalid body; `503 {"detail":"Authentication service unavailable"}` for PostgreSQL errors |
| `GET /auth/me` | Yes, valid `finsight_session` cookie | None | `200` with the same `UserView` fields | `401 {"detail":"Authentication required"}` for absent/invalid/expired/revoked session; `503` database failure |
| `POST /auth/logout` | Cookie optional; valid allowed `Origin` if supplied | None | `204`, cookie deleted; matching session revoked when present | `403` disallowed origin; `503` if revocation hits a database error |

`POST /auth/mfa/verify` accepts the challenge token and authenticator code and returns the user and session cookie on success. The browser keeps the challenge in memory. Factor enrollment, activation, listing and revocation are API operations under `/auth/mfa`. Session inspection and revocation use `/auth/sessions`. Connections use `/api/v1/connections`. The capabilities endpoint at `/api/v1/admin/authorization/capabilities` accepts `X-Request-ID` with legacy `request_id` fallback for correlation and always generates its own request ID.

The API also exposes FastAPI's generated OpenAPI document and interactive `/docs` in the current application. These are development/API inspection endpoints, not additional product capabilities. There is no public registration endpoint. Recovery and invitations use versioned routes.

## Request logging and audit correlation

The API emits one JSON event on stderr for each HTTP request reaching the application middleware. CORS preflight responses handled outside this middleware are excluded. The server assigns a fresh `X-Request-ID` and reuses it in health and capabilities response bodies. A valid `X-Correlation-ID` UUID links related requests to authentication audit records. The capabilities response retains its existing client correlation field independently. Free-form client request IDs are excluded from logs.

The event records UTC time, service, level, outcome, HTTP method, registered route template, status, elapsed milliseconds and the two identifiers. Unknown paths use `unmatched`. Raw paths, queries, headers, bodies and exception text are omitted. A failure before response start returns a generic 500. Streaming errors after headers have been sent propagate to the server. These events do not replace the database audit trail.

## Public health contracts

`GET /api/v1/health/live` returns process state without dependency I/O. `GET /api/v1/health/ready` checks throttle configuration and PostgreSQL read access to current application tables. It optionally calls `GET /api/version` at the operator-configured `OLLAMA_BASE_URL` with a one-second socket timeout. Readiness reports ready or degraded in `data.status`. Required dependency failure returns 503. Both routes return a generated request ID, use a generic error envelope on failure and enforce separate per-worker limits. See the [operations procedure](../release/RELEASE_README.md#fin-83-probe-and-recovery-procedure).

## Persistence and configuration ownership

PostgreSQL is the source of truth for the existing identity data. Migrations create `roles` (unique role key and constrained scope), `users` (case-insensitive unique email, status, nullable password hash and platform-role reference), `auth_sessions` (user FK with cascade, unique token digest, expiry/revocation timestamps), `permissions`, and `role_permissions`. The migration enforces that `users.platform_role_id` references a platform-scoped role. Workspace roles are seeded separately from platform.admin. This is only the implemented subset; consult the schema/ERD reference for canonical broader target entities. No supplied full schema, workspace schema, or optional trading schema is applied by this app.

The checksum ledger serializes migration runs and rejects drift. See ADR 0006. Application rollback leaves the schema intact. New installations should use the setup in the root README.

| Variable | Consumer | Meaning and safe baseline |
|---|---|---|
| `AUTH_THROTTLE_SECRET` | FastAPI | Required for login throttling. Generate a private random value of at least 32 bytes. |
| `DATABASE_URL` | FastAPI | PostgreSQL connection string; required. Keep credentials in ignored local `.env` or an approved secret manager. |
| `WEB_ORIGIN` | FastAPI | Exact allowed browser origin; local example `http://localhost:3000`. |
| `SESSION_TTL_MINUTES` | FastAPI | Idle/session policy input, 1–10080 minutes; default 60. |
| `COOKIE_SECURE` | FastAPI | Production forces Secure and rejects non-HTTPS requests. Set true in deployed environments. |
| `APP_ENV` | FastAPI | Environment marker; absent defaults to development for cookie behavior. Set production explicitly in deployment. |
| `API_BASE_URL` | Next.js server | API origin read at runtime; local example `http://localhost:8000`. No credentials or path. |

`.env.example` and `apps/web/.env.example` contain placeholders/examples only. Add new configuration through an explicit variable name, purpose, validation, safe local example, deployment guidance, and tests; never add actual credentials or unsafe production defaults to tracked files.

## Local development and test entry points

Follow the root [README](../../README.md) for installation, bootstrap, service commands and optional dependencies.

Test entry points documented in the README are backend pytest with coverage, `npm run test:ui`, and `python scripts/run_live_e2e.py`. The latter and PostgreSQL integration tests require a disposable migrated database; browser tests require Playwright Chromium. CI uses locked dependencies and test-only PostgreSQL values.

## Compatibility and change rules

1. **HTTP contracts:** current API paths are unprefixed and have no formal `/v1` policy. Do not claim route versioning already exists. Preserve existing field meaning, status codes, cookie behavior, and generic auth errors. Additive optional response fields are generally safer than renaming/removing fields or changing error/status behavior. For an incompatible contract, first propose/version the public API strategy, document a deprecation window and consumer migration, update OpenAPI/examples and tests, and obtain review before release.
2. **Errors and privacy:** retain stable status classes and JSON `detail` envelope; do not return stack traces, SQL/provider detail, passwords, raw session tokens, or account-existence distinctions. Validation remains 422, authentication 401, origin rejection 403, and unavailable persistence 503 for the current auth slice.
3. **Database:** schema changes must be new versioned migrations; do not edit the reference SQL/PDF or rewrite applied migration history. Validate forward migration on disposable PostgreSQL. Prefer backward-compatible expand/contract; an app rollback does not imply a database downgrade is safe.
4. **Environment:** runtime configuration is separated from code. Validate new settings, document required/optional status and safe defaults, keep real values out of templates/logs, and add ignored local values only to local env files/secret managers.
5. **Dependencies:** exact direct pins and lockfiles are authoritative for installs (`npm ci`, pip lock files). Update manifests and locks together, run consistency/security checks and relevant builds/tests, and review install scripts rather than broadly permitting them.
6. **Artifacts:** release packages carry a version and commit SHA when built from a commit, timestamp/checksum metadata, and a separate checksum. A local artifact with no commit SHA is not a committed release. Promote the same verified artifact; retain previous known-good artifacts for rollback. Deployment is not configured in this repository.
7. **Acceptance:** relevant unit, PostgreSQL integration, frontend interaction and live smoke checks must pass as applicable. CI also checks build, dependency/security and repository hygiene. Do not call GitHub checks passed based on local runs; record unexecuted or infrastructure-blocked checks honestly.

## Architecture Decision Records

- [ADR-0001: Modular Next.js and FastAPI application](adr/0001-modular-nextjs-fastapi.md)
- [ADR-0002: PostgreSQL as structured source of truth](adr/0002-postgresql-source-of-truth.md)
- [ADR-0003: Opaque database-validated sessions](adr/0003-opaque-server-validated-sessions.md)
- [ADR-0004: Versioned migrations and environment configuration](adr/0004-migrations-and-environment-configuration.md)
- [ADR-0005: CI quality and versioned release artifacts](adr/0005-ci-quality-and-release-artifacts.md)

- [ADR-0006: Account boundaries, diagnostics and migration ownership](adr/0006-sprint-one-runtime.md)

[Personal dashboard API and persistence](dashboard-layout.md)

[Portfolio activity imports and saved risk runs](portfolio-risk.md)

[Market ingestion, verification and explorer](market-explorer.md)

[Market snapshots and personal watchlists](market-watchlists.md)

[Daily analysis and portfolio snapshots](analytics.md)

[Private documents and local research](text-library.md) and [period analysis](analytics.md#period-analysis-and-csv)

[Private reports and account controls](report-controls.md) covers risk reports, rendering, notification preferences and reviewed profile downloads.

[Analyst collections and calculations](analyst.md) covers private evidence filters, verified market results and issue feedback.

See [Research conversations and evidence briefs](research-conversations.md) for setup, source visibility, streaming and text downloads.

[Historical simulations](backtests.md) covers simulation costs, fill timing, run comparisons, holdout validation, JSON downloads and API.

[Versioned strategies and paper monitors](strategy-library.md)

[Screening and signal history](screening.md) covers saved filters, ranked results, base strategy evaluation and acknowledgement.

[Screen alerts and scheduled scans](alerts.md) covers worker operation, threshold rules and the Overview inbox.

[Watchlist workflows](workflows.md) covers creation, test previews, publishing and restoring versions, scoped notifications and execution monitoring.

[Background indexing and retrieval evaluation](document-indexing.md) describes leases, failure recovery, hybrid ranking and citation checks.
