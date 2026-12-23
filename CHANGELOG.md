# Changelog

All notable changes to FinSight AI will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Enabled deterministic pgvector search and indexing tests, coverage enforcement, performance checks, traceability validation and manual CI runs. Updated locked dnspython and semver dependencies following dependency audits.

- Added [integration and recovery checks](docs/release/phase-8-readiness.md) for workspace continuity, keyboard navigation, dashboard recovery and PostgreSQL restore from a synthetic backup. The release workflow checks the extracted package before upload.

- Added [report and account controls](docs/architecture/report-controls.md) with migration 0029. Save risk analyses, archive private briefs, download printable HTML, CSV and JSON, verify receipts, mute in-app alerts and retrieve approved profile exports.

- Added [analyst collections and calculations](docs/architecture/analyst.md), metadata filters, saved evidence comparisons and private issue feedback with migration 0028.

- Added [private strategy versions](docs/architecture/strategy-library.md), paper balances, position and exit controls, expanding walk-forward tests and scheduled signals with bounded retries in migration 0027.

- Added [activity import previews and saved portfolio stress runs](docs/architecture/portfolio-risk.md), comparison, exposure limits and CSV downloads with migration 0026.

- Added the [local market explorer](docs/architecture/market-explorer.md), migration 0025, feed history, quality checks, snapshot reconciliation, mover filters and dated CSV exports.

- Document research now includes background semantic indexing, cancellation and retries, filtered hybrid retrieval, source highlighting and synthetic evaluation checks. Apply migration 0024 and run the operations worker for queued builds.

- Preview private watchlist workflows, publish or restore source configurations and review run durations, versions and outcome counts.

- Watchlist research workflows with pinned screening rules, scoped alerts, schedules and private execution history. Requires migration 0023.

- Screen-based threshold alerts, optional scheduled scans in the operations worker and private notification history on Overview. Requires migration 0022.

- Private instrument screening with versioned filters, ranked runs, match explanations, saved strategy signals and acknowledgement history. Requires migration 0021.

- Backtests can compare two saved runs, evaluate moving-average windows on separate training and holdout dates, and download a private JSON record.

- Private synthetic backtests with next-close fills, configurable costs, benchmark curves and saved history. Requires migration 0020.

- Private research threads with multi-document citations, stop, regeneration, feedback, archive and saved evidence briefs with text download. Requires migration 0019.
- Isolated PDF text extraction, labeled CSV records, Markdown, title editing, document versions and historical preview.
- Optional pgvector indexing, local Ollama semantic retrieval and verified source quotes with a disposable integration drill.
- Period attribution, closing exposure, correlation heatmap, historical VaR and expected shortfall, and authorized CSV downloads.
- Private development text uploads, owner-scoped keyword search, source offsets, preview and duplicate recognition.
- Portfolio history with dated USD activity, cash-flow-adjusted returns, realized and unrealized results, benchmark comparison, drawdown charts and risk measures on synthetic data.
- Extended daily demo series, configurable technical indicators, matched-date instrument comparison and private manual USD portfolio snapshots.
- Local synthetic market snapshots, instrument search, private watchlists and daily line and candlestick charts with date filters.
- Personal dashboard layouts with workspace permissions, saved ordering, resizing and stale edit detection.
- Administrator invitations, password recovery, private workspace membership, profile-only API credentials and operator-reviewed privacy requests.
- Responsive dashboard, saved session time zones, session management, model discovery and versioned settings with explicit activation and rollback.
- PostgreSQL-backed diagnostic jobs, attempt limits, lease recovery, execution history and checksummed migrations.
- Structured API request logs with server-generated request IDs and audit correlation UUIDs. Documented startup commands disable raw Uvicorn access logs.
- Public process and readiness probes with PostgreSQL checks, optional Ollama status and a local outage drill.
- Disposable PostgreSQL test runner and a shared bootstrap for development and CI.

### Fixed
- Browser MFA challenge handling, step-up preflight and request ID compatibility.
- Setup instructions for migrations and login throttling, plus recognition of multiline test records.

### Changed
- Updated Next.js from 16.4.2 to 16.4.6 and switched the live browser runner to the readiness probe.

### Planned
- Sprint 2 market data ingestion adapters and quantitative analysis services.
- Local LLM inference integration via Ollama adapter interface.
- Read-only financial metric calculation engine.

---

## [0.1.0] - 2026-10-31

### Added
- **Release Management & SBOM (FIN-81 / FS-11-10):**
  - Automated CycloneDX 1.5 JSON Software Bill of Materials (SBOM) generator in `scripts/generate_sbom.py`.
  - Auditable defect triage and regression traceability registry in `docs/release/DEFECT_REGISTRY.md`.
  - Version baseline identification, release bundle packaging with checksums (`.sha256`) and build metadata (`.build-info.json`).
- **CI Quality Gates (FIN-73 / FS-11-02):**
  - Pull request aggregate quality gate (`scripts/ci_gate.py`) requiring positive passage of frontend, backend, e2e, hygiene, dependency-security, and release packaging jobs.
  - Branch protection integration on `main` for `Required quality gates`.
- **Identity & Authentication (FIN-13 / FS-01-01, FIN-16 / FS-01-04):**
  - Argon2id password hashing and constant-time credential comparison.
  - Multi-factor authentication (TOTP) enrollment and verification.
  - HttpOnly secure session cookies and CSRF protection.
- **Login Throttling & Audit Logging (FIN-14 / FS-01-03, FIN-83 / FS-11-12):**
  - Exponential backoff and brute-force throttling on login attempts.
  - Immutable audit event logging for identity and security state transitions.
- **Role-Based Access Control & Isolation (FIN-15 / FS-01-02, FIN-17 / FS-01-05):**
  - Role-based permissions (`admin`, `analyst`, `viewer`).
  - Workspace and user connection scoping with zero cross-tenant leakage.
- **Architecture & API Documentation (FIN-78 / FS-11-07):**
  - OpenAPI 3.1 schema specification and ADR-0006 versioning strategy.
  - Strict input validation models and comprehensive error response schemas.

### Fixed
- **DEF-001:** Resolved Starlette exception handling deprecation warning in HTTP exception middleware (`apps/api/tests/test_auth_unit.py::test_exception_handling_format`).
- **DEF-002:** Addressed concurrent login throttling race condition during rapid credential retry attempts (`apps/api/tests/test_throttle.py::test_login_rate_limiting_threshold`).
- **DEF-003:** Corrected migration ordering and dependency sequence for user connection records (`apps/api/tests/test_identity_constraints.py::test_user_foreign_key_constraints`).
- **DEF-004:** Isolated Playwright browser smoke test contexts to prevent session cross-contamination (`apps/api/tests/test_auth.py::test_session_cookie_revocation_on_logout`).
- **DEF-005:** Fixed CI aggregate gate to explicitly catch skipped or missing prerequisite workflows (`apps/api/tests/test_ci_gate.py::test_missing_required_job_fails_the_aggregate`).

### Security
- Mandated Release 1 read-only financial research boundary (no broker order routes or execution permissions enabled).
- Pinned and locked all backend dependencies (`apps/api/requirements.lock`) and frontend packages (`apps/web/package-lock.json`).
- Automated dependency vulnerability scanning with `npm audit` and `pip-audit`.
