# FinSight AI

FinSight AI is a read-only financial research platform in development. Sprint 1 includes a Next.js dashboard, FastAPI authentication and settings, PostgreSQL-backed workspaces and a model diagnostics worker. See [Sprint 1 evidence](docs/requirements/sprint-1-review.md) for verified scope and open gates.

See the [Phase 8 integration and recovery review](docs/release/phase-8-readiness.md) for local package results and remaining release gates.

## Local prerequisites

- Node.js 20.9 or newer and npm 10 or newer. Node.js 22 LTS is recommended.
- Python 3.12 or newer and `venv`/`pip`.
- PostgreSQL 16 or newer for authentication and sessions.
- macOS, Linux, or Windows with WSL.

Use a private development database. Install OpenSSL for the local HTTPS test. Ollama is optional for basic login and workspace use. Never put credentials in the repository.

## Verify the checkout without a configured database

From the repository root, with PostgreSQL 16+ tools (`initdb`, `pg_ctl`, `psql`) on PATH, run as a non-root user. Stop any local Next.js dev server for this checkout first.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r apps/api/requirements-dev.lock
(cd apps/web && npm ci && npx playwright install chromium)
.venv/bin/python scripts/check_local.py --browser
npm --prefix apps/web run build
```

The runner creates a temporary PostgreSQL cluster on a private Unix socket, applies all application migrations, runs pytest and both browser suites, then stops and removes the cluster. Omit `--browser` for backend checks alone. The UI suite uses mocked responses. The live test uses FastAPI and PostgreSQL. To exercise the standalone build after building, prefix the runner command with `FRONTEND_DIR=apps/web/.next/standalone`.

## Configure and start

1. Clone the repository and enter its root directory.
2. Copy `.env.example` to the repository root as `.env`. Generate a unique random `AUTH_THROTTLE_SECRET` (at least 32 bytes) using the example in the template and store it only in the ignored file. Set `DATABASE_URL` to a local PostgreSQL database accessible only to your development user and keep it in this ignored file. Copy `apps/web/.env.example` to `apps/web/.env.local`; `API_BASE_URL` configures the browser app's API target at runtime, and the frontend bundle can be promoted unchanged between environments.
3. Install the locked API dependencies before running migrations. Create a database matching your URL, then apply the twenty-nine numbered migrations. Use shell-safe quoting in the trusted local file.

   ```sh
   set -a; . ./.env; set +a
   python3 -m venv .venv
   . .venv/bin/activate
   python -m pip install -r apps/api/requirements-dev.lock
   createdb finsight
   sh scripts/bootstrap_db.sh
   ```

   The migration ledger records names and checksums. Rerun the script on a managed development database to apply pending versions. An old database without a ledger needs a reviewed migration plan. Use a separate new database for this setup. Never apply the full reference schema.

4. Start the API in the same terminal.

   ```sh
   python -m uvicorn app.main:app --no-access-log --app-dir apps/api --host 127.0.0.1 --port 8000
   ```

   On Windows, use WSL for the shell commands and Unix socket test runner.

5. In a separate terminal, provision accounts from an administrator-controlled shell. This command prompts for the initial password without displaying it; it requires local database access and no public registration endpoint exists:

   ```sh
   . .venv/bin/activate
   cd apps/api
   python -m app.provision_user analyst@example.com "Analyst"
   ```

   Accounts receive no platform permissions by default. Bootstrap a trusted administrator with `python -m app.provision_user admin@example.com "Administrator" --platform-admin`. The administrator can invite people from Administration. Any signed-in user can create a workspace and manage its members. Workspace roles never confer global privileges.

6. In a second terminal, install and start the web app:

   ```sh
   cd apps/web
   npm ci
   npm run dev
   ```

7. Open <http://localhost:3000> and sign in with the provisioned account. The API documentation is at <http://127.0.0.1:8000/docs>.

Stop either development server with `Ctrl+C`. The API binds to loopback for local development. In deployed HTTPS environments set `COOKIE_SECURE=true`, configure `WEB_ORIGIN` to the exact frontend origin, and use a TLS-terminating deployment. `SESSION_TTL_MINUTES` controls the session lifetime (1–10080 minutes; default 60).

Keep `--no-access-log` in the API command so Uvicorn does not duplicate request events with raw URLs. The API writes structured JSON to stderr. Use the response `X-Request-ID` to locate an event and `X-Correlation-ID` to match authentication audit records.

## Local services

For local invitations and recovery, set `LOCAL_MAILBOX=~/.finsight/test-mail` in the ignored root environment file. Use a private directory outside the checkout. Open the newest .eml file locally, enter the code under **Use a code**, then discard that message. Never share a code. Leave SMTP settings blank for local testing. Configure the encrypted development secret store in the same file for MFA and provider secrets. Never use the test fake store for a deployment.

To enable model discovery, set `OLLAMA_BASE_URL` to your approved running Ollama origin. Restart the API and worker after environment changes. Administrators can discover models, save drafts, activate versions and queue a short diagnostic. The same worker handles due screen scans without requiring a model. Use a separate terminal from the root for the worker.

```sh
. .venv/bin/activate
cd apps/api
python -m app.operations --watch
```

## Check the running API

```sh
curl -fsS http://127.0.0.1:8000/api/v1/health/live
curl -fsS http://127.0.0.1:8000/api/v1/health/ready
```

Liveness only checks the process. Readiness returns 503 for missing login throttling configuration or inaccessible database tables. Optionally set `OLLAMA_BASE_URL` to a trusted origin such as `http://127.0.0.1:11434`. An Ollama outage produces HTTP 200 with degraded status so sign-in can continue. See the [recovery procedure](docs/release/RELEASE_README.md#fin-83-probe-and-recovery-procedure).

## Authentication flow and tests

- `POST /auth/login` accepts an email and password, verifies the Argon2id password hash, and sets an opaque `HttpOnly`, `SameSite=Lax` session cookie. Only the SHA-256 digest of the random cookie value is stored in PostgreSQL.
- `GET /auth/me` requires a valid, unrevoked, unexpired session and returns the signed-in user profile. Protected API routes should use the same backend dependency; frontend state is not an authorization boundary.
- Platform administration uses the persisted `platform.admin` permission. Workspace membership and personal resource ownership are checked separately by the API. The Next.js cookie redirect is a navigation aid.
- `POST /auth/logout` revokes the current database session and clears the cookie. Login errors use the same public message for unknown users and incorrect passwords.
- No public registration is available. Use an invitation or request password recovery. Both workflows accept a single-use code, expire after 20 minutes and revoke prior sessions on password change.
- Configure `DATABASE_URL` for a disposable development/test database before applying migrations or running integration tests. Install `apps/api/requirements-dev.lock` in the Python environment, then run the layers independently from the repository root:
  - Backend line and branch coverage (unit tests need no database; integration tests require all application migrations): from the repository root, set `DATABASE_URL` to a disposable migrated PostgreSQL database and run `.venv/bin/python -m pytest -q --cov=app --cov-branch --cov-report=term-missing --cov-report=xml:coverage.xml --cov-report=html:htmlcov apps/api/tests`. This writes a machine-readable `coverage.xml` and browsable `htmlcov/index.html`; reports are ignored local build output.
  - Frontend interaction tests: from `apps/web`, run `npm ci`, `npx playwright install chromium`, and `npm run test:ui`. These tests use deterministic API responses.

The current Playwright setup reports interaction results but does not instrument frontend source for line or branch coverage. No frontend percentage is reported until a source-coverage integration is selected and configured.
  - Run `python scripts/run_live_e2e.py` with a migrated disposable test database. It provisions two synthetic identities, checks normal and administrator flows with an offline local Ollama target, then soft-deletes the identities. Test records remain until the disposable database is discarded.
- The browser suite needs Playwright Chromium (`npx playwright install chromium`). PostgreSQL integration and live smoke require the disposable migrated schema; tests do not apply migrations to a database automatically.
- For deployed environments, use HTTPS and set `COOKIE_SECURE=true`. Do not use the development HTTP cookie setting outside loopback development.

## Continuous integration

`.github/workflows/ci.yml` runs for every pull request and for pushes to `main` and version tags. Frontend interaction/build, backend migration/tests, browser smoke, repository hygiene, dependency/security scanning, and release packaging run as separate jobs. The `Required quality gates` job reports failure unless every required job succeeds, including jobs that are cancelled or skipped. Playwright UI and E2E reports are retained as workflow artifacts for 14 days; a missing expected report fails its upload step.

To make the default branch reject changes with failing checks, branch protection on `main` is configured to require the `Required quality gates` status check. Ordinary pull requests cannot be merged if any required pipeline job fails, is cancelled, or is skipped.

## Repository layout

```text
apps/
  api/       FastAPI auth API, versioned migration, tests, requirements, and lock
  web/       Next.js application and npm lockfile
Component_diagrams/  Read-only architecture references
Database/            Read-only schema and backlog references
Dcos/                Read-only project documents
```

Current runtime architecture, API contracts, compatibility rules, and ADRs: [Architecture documentation](docs/architecture/README.md).

See the [API and permissions guide](docs/architecture/sprint-1-api.md) and [release procedure](docs/release/RELEASE_README.md). Trading, market data feeds and financial calculations are outside this implementation.

## Branches and review

- Keep `main` releasable. Use short-lived branches named `codex/<issue>-<short-description>` or `<issue>-<short-description>`.
- Open a pull request for changes; include the Jira key, scope, test commands and observed results, and any known limitations.
- Request review from another engineer before merging. Do not merge with failing required checks; do not claim CI is configured until a workflow exists and has been verified.
- Keep project source documents read-only. Use `conversation.txt` for questions/decisions and `IMPLEMENTATION_STATUS.txt` for implementation evidence.

## Troubleshooting

- **Port already in use:** stop the other process or choose an unused port and update the corresponding start command and local configuration.
- **Python package installation fails:** confirm Python 3.12+ is active, recreate the virtual environment if it is corrupted, and rerun the install command.
- **Python dependencies change:** update the direct pins in `apps/api/requirements.txt`, install them into a clean virtual environment, then refresh `apps/api/requirements.lock` with `python -m pip freeze > apps/api/requirements.lock`.
- **`npm ci` reports a lockfile mismatch:** use the committed `package-lock.json`; do not replace `npm ci` with an unpinned install in clean setup instructions.
- **Web page cannot reach the API:** confirm the API process is running and `API_BASE_URL` in `apps/web/.env.local` points to its local URL; confirm `WEB_ORIGIN` matches the browser page origin.
- **Login returns a service-unavailable error:** confirm `DATABASE_URL` points to the migrated local database and that PostgreSQL is accepting connections.
- **A session cookie is missing over local HTTP:** confirm `COOKIE_SECURE=false` is set only in the local development `.env`; use `COOKIE_SECURE=true` behind HTTPS in deployed environments.

## Continuous integration

Pull requests, pushes to main, version tags and manual runs use the required quality gates in `.github/workflows/ci.yml`. Backend tests use PostgreSQL 16 with pgvector and a 90% combined line and branch coverage minimum. Set `TEST_PGVECTOR=1` with the disposable local runner to exercise deterministic vector tests. Real Ollama tests remain opt-in. The browser job checks dashboard latency across 20 reloads. Each release artifact must pass checksum verification and a synthetic database recovery rehearsal before upload. Inspect `recovery.json` alongside the package and SBOM.

## Versioned build and deployment

The repository currently has no configured hosting target, deployment credentials, staging environment, or production environment. FIN-74 therefore produces a versioned downloadable build bundle; it does not deploy the application. The existing GitHub Actions workflow builds the standalone Next.js frontend, checks the FastAPI backend against its lock and disposable PostgreSQL tests, and packages both only after the CI jobs pass. CI bundles are named `finsight-<version>-<commit-prefix>.tar.gz` and include `RELEASE-METADATA.json` with version and full commit SHA. A sibling `.build-info.json` records the UTC packaging timestamp and archive checksum; `.sha256` independently verifies the exact archive. A local bundle without a source commit is named by version and records a null commit SHA. Pull-request/main builds use the package version; a `v<semver>` tag uses that tagged version. GitHub Actions retains the package artifact for 90 days.

The bundle contains a Node.js 22 standalone frontend and the FastAPI source, pinned backend runtime lockfile, and versioned migrations. The frontend reads `API_BASE_URL` from the frontend server's runtime environment through `/api/runtime-config`; the value must be an origin such as `https://api.example.com`, without credentials or a path. Backend runtime configuration uses `DATABASE_URL`, `WEB_ORIGIN`, `SESSION_TTL_MINUTES`, `COOKIE_SECURE`, `APP_ENV`, and `AUTH_THROTTLE_SECRET`. See the release guide for MFA prerequisites. Supply secrets through the chosen deployment platform's secret manager, never through the bundle or repository. Configure a least-privileged database runtime role separately from the migration role, TLS, backups, readiness/monitoring, and operator-owned RTO/RPO before production use.

Deployment and rollback runbook: [docs/release/RELEASE_README.md](docs/release/RELEASE_README.md). A deployment owner must select and configure the hosting target and protected environments before any deployment workflow can be added. Do not apply `Database/schema_optional_trading.sql`; Release 1 has no broker execution capability.


Requirements and story traceability: [matrix](docs/requirements/traceability-matrix.md), [SRS addendum](docs/requirements/srs-addendum.md), [requirement register](docs/requirements/traceability-requirements.csv), and [story register](docs/requirements/traceability-stories.csv).

Follow the [component phases](docs/requirements/component-phases.md) and [capability inventory](docs/requirements/implementation-plan.md). See [indexing and evidence evaluation](docs/architecture/document-indexing.md) for the background worker and hybrid search. The [dashboard layout contract](docs/architecture/dashboard-layout.md) describes saved metrics and conflict handling.

[Market explorer and ingestion](docs/architecture/market-explorer.md) covers snapshot verification and filtered exports.

[Local sample market data and watchlists](docs/architecture/market-watchlists.md) includes the optional synthetic import command. A new database starts without prices.

[Indicators, comparisons and portfolio valuations](docs/architecture/analytics.md) use the extended demo. Rerun the sample importer after upgrading an older two-day installation.

[Activity imports and saved stress tests](docs/architecture/portfolio-risk.md) include a reproducible USD example.

[Portfolio performance and transaction history](docs/architecture/analytics.md#performance-and-transaction-history) includes a reproducible two-day example and calculation assumptions.

Open Performance for [period analysis and CSV](docs/architecture/analytics.md#period-analysis-and-csv). Open Documents for the [private document and research library](docs/architecture/text-library.md). Use synthetic samples only. PDF extraction requires isolated Poppler. Vector search requires optional pgvector and a local embedding model. Uploads are disabled in production.

[Private reports and account controls](docs/architecture/report-controls.md) covers risk reports, rendering, notification preferences and reviewed profile downloads.

[Analyst collections and calculations](docs/architecture/analyst.md) covers private evidence filters, verified market results and issue feedback.

See [Research conversations and evidence briefs](docs/architecture/research-conversations.md) for setup, source visibility, streaming and text downloads.

[Strategy library](docs/architecture/strategy-library.md) covers version publication, paper balances, walk-forward evaluation and scheduled signals.

[Historical simulations](docs/architecture/backtests.md) covers simulation costs, fill timing, run comparisons, holdout validation, JSON downloads and API.

[Screening and signal history](docs/architecture/screening.md) covers saved filters, ranked results, base strategy evaluation and acknowledgement.

[Screen alerts and scheduled scans](docs/architecture/alerts.md) covers worker operation, threshold rules and the Overview inbox.

[Watchlist workflows](docs/architecture/workflows.md) covers creation, test previews, publishing and restoring versions, scoped notifications and execution monitoring.
