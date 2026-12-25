# FinSight AI

[![CI quality gates](https://github.com/sandeephgowda8618/FinSight_AI/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/sandeephgowda8618/FinSight_AI/actions/workflows/ci.yml)

FinSight AI is a financial research workspace for exploring market history, testing investment ideas, and tracing research findings back to their sources. An analyst can compare instruments, simulate a strategy with transaction costs, inspect individual fills, and save a report for later review.

**Current scope** · The application uses synthetic daily USD prices. It supports paper simulations and private research. It has no live market feed, broker connection, or order execution. Production document uploads remain disabled pending scanning and operational review.

[Quick start](#quick-start) · [Try the demo](#try-the-demo) · [Architecture](#architecture) · [Testing](#testing) · [Delivery](#delivery) · [Documentation](#documentation)

## What you can do

| Area | Workflow | Guide |
| --- | --- | --- |
| Dashboard and workspaces | Create a workspace, manage members, customize the overview, and follow background jobs. | [Dashboard layouts](docs/architecture/dashboard-layout.md) |
| Market research | Build personal watchlists, compare price series, inspect missing observations, and export dated snapshots. | [Market explorer](docs/architecture/market-explorer.md) |
| Portfolio analysis | Import activity, value holdings, compare benchmark returns, and test risk scenarios. | [Portfolio risk](docs/architecture/portfolio-risk.md) |
| Strategy testing | Screen instruments, simulate historical trades, compare strategies, and review scheduled paper signals. | [Backtests](docs/architecture/backtests.md) · [Strategies](docs/architecture/strategy-library.md) |
| Document research | Organize private documents, search passages, and inspect the quotations behind a response. | [Document indexing](docs/architecture/document-indexing.md) · [Research conversations](docs/architecture/research-conversations.md) |
| Reporting | Save research briefs and risk reports, download supported formats, and verify export receipts. | [Reports and account controls](docs/architecture/report-controls.md) |

## Project approach

FinSight separates **financial calculations** from **model-assisted research**. The application calculates valuations, returns, and simulated fills from recorded inputs. An optional local model helps find and select relevant passages from documents.

- **Make results reproducible.** Market snapshots identify the observations used. Saved simulations retain their settings, so you can change a form and still inspect the original result.
- **Respect time and missing data.** A signal calculated at one close can execute only at a later observed close. An unavailable quote stays unavailable. A volume of zero remains a valid observation.
- **Keep evidence inspectable.** Research answers link to source passages. When the available documents do not support an answer, the application can report insufficient evidence.
- **Check access at the API.** Workspace membership, personal ownership, and platform administration are separate checks. Sharing a workspace does not automatically share private research or portfolios.

## Architecture

```mermaid
flowchart LR
    Browser[Browser] -->|Pages and runtime config| Web[Next.js and React]
    Browser -->|HTTP API and session cookie| API[FastAPI]
    API -->|Queries and queued work| DB[(PostgreSQL 16)]
    Worker[Python worker] -->|Claim jobs and save results| DB
    API -.->|Optional research| Model[Local Ollama]
    Worker -.->|Indexing and diagnostics| Model
```

The Next.js server supplies the API origin through `/api/runtime-config`. The browser calls FastAPI directly. PostgreSQL holds sessions, workspace permissions, market snapshots, research records, job state, and audit events. The worker handles scheduled scans, strategy signals, document indexing, and model diagnostics. Semantic retrieval uses the optional pgvector extension.

See the [architecture overview](docs/architecture/README.md) and [API and permissions guide](docs/architecture/sprint-1-api.md) for component boundaries and access rules.

## Quick start

Use macOS, Linux, or Windows with WSL. Install **Python 3.12**, **Node.js 22**, **npm 10+**, and **PostgreSQL 16**. Start PostgreSQL and use a local role that can create a development database. Ollama and pgvector are optional for the market demo.

### 1. Install dependencies

If you already have a checkout, open its root directory and skip the first two commands.

```sh
git clone https://github.com/sandeephgowda8618/FinSight_AI.git
cd FinSight_AI
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r apps/api/requirements-dev.lock
npm --prefix apps/web ci
cp -n .env.example .env
cp -n apps/web/.env.example apps/web/.env.local
```

### 2. Configure local settings

Edit the two ignored files before continuing. Keep credentials out of Git. Use `localhost` consistently in the browser and API origin so the session cookie works across local ports.

| File | Setting | Local value |
| --- | --- | --- |
| `.env` | `DATABASE_URL` | Replace the template credentials with those of your local PostgreSQL role. Use the database name `finsight`. |
| `.env` | `AUTH_THROTTLE_SECRET` | Generate a unique secret with the command below and save it only in this file. |
| `.env` | `APP_ENV` | Add `APP_ENV=development` for the local demo. |
| `.env` | `WEB_ORIGIN` | `http://localhost:3000` |
| `.env` | `COOKIE_SECURE` | `false` for local HTTP only. Use `true` with HTTPS in deployed environments. |
| `apps/web/.env.local` | `API_BASE_URL` | `http://localhost:8000` without a path or credentials |

```sh
python -c 'import secrets; print(secrets.token_urlsafe(48))'
```

### 3. Create the database and your first account

Use a new private database. Make sure `createdb` targets the same PostgreSQL server and role as `DATABASE_URL`. The following commands assume a trusted, shell-compatible local `.env`.

```sh
set -a
. ./.env
set +a
createdb finsight
sh scripts/bootstrap_db.sh
(cd apps/api && python -m app.provision_user analyst@example.com "Demo Analyst")
(cd apps/api && python -m app.demo_market)
```

Choose a password at the hidden prompt. There is no shared default password or public registration. Use a new email because provisioning an existing account can replace its credentials. For a separate trusted administrator, run the provisioning command with a different email and append `--platform-admin`.

The bootstrap script records migration checksums. Rerun it to apply pending migrations to a managed development database. Keep the reference SQL in `Database/` separate from application migrations. A database without a migration ledger needs a reviewed upgrade plan.

### 4. Start the application

Run each command in a separate terminal from the repository root. The commands below use the project virtual environment directly.

**API**

```sh
.venv/bin/python -m uvicorn app.main:app --app-dir apps/api --host 127.0.0.1 --port 8000 --no-access-log
```

**Web application**

```sh
npm --prefix apps/web run dev
```

**Worker** · Start this process when using scheduled tasks, indexing, or model diagnostics.

```sh
(cd apps/api && ../../.venv/bin/python -m app.operations --watch)
```

Open [FinSight AI](http://localhost:3000) and sign in with `analyst@example.com` and the password you chose. Explore the running API through [Swagger UI](http://localhost:8000/docs). Stop each process with `Ctrl+C`.

## Try the demo

### Test a strategy on synthetic prices

1. Open **Workspaces** and create a workspace named **Demo Research** with slug `demo-research`.
2. In **Watchlists**, create a list and add `DEMOA` and `DEMOB`. The sample contains 90 synthetic weekdays ending January 6, 2026.
3. In **Market**, select `DEMOA` and filter to January 5–6, 2026. Expect two daily records. Compare `DEMOB`, which includes zero volume, with `DEMOC`, which has no price series.
4. Open **Backtests**. Select `DEMOA`, use `DEMOB` as the benchmark, choose the full sample period, and set the starting cash, moving average window, fees, and slippage. Run the simulation.
5. Reopen the saved run. Compare its equity curve with the benchmark and expand the fills to see how execution timing and costs changed the result.

The [sample data guide](docs/architecture/market-watchlists.md) explains how to reload the fixture. Replaying identical data reuses the existing snapshot.

### Trace a research answer to its source

This walkthrough uses keyword search and works without Ollama or pgvector. Use only synthetic documents in the development environment.

1. Save a plain text file named `Notes.txt` containing the sentence “Margin increased in the west.”
2. In **Documents**, select your demo workspace, choose the file, and click **Upload document**. Enter `Margin` under **Keywords** and click **Search documents**.
3. In **Research**, start a conversation titled **Margin check**. Enter `Margin` in **Research question** and click **Send question**.
4. Click **Inspect source** to compare the highlighted passage with the original note. Reload the page and reopen **Margin check** to verify that the conversation was saved.

For a second exercise, add a CSV with a different regional margin and compare the two sources. The [research guide](docs/architecture/research-conversations.md) explains how document replacement affects saved citations.

## Optional services and account controls

- **Local AI.** Set `OLLAMA_BASE_URL` to an approved running origin, such as `http://127.0.0.1:11434`. Restart the API and worker. A platform administrator can discover models, activate a configuration, and queue diagnostics. Follow the [document library guide](docs/architecture/text-library.md) for extraction, embedding configuration, and pgvector setup.
- **Invitations and recovery.** For local testing, set `LOCAL_MAILBOX` to a private directory outside the checkout and leave SMTP settings blank. Read the latest local message, enter its single-use code under **Use a code**, and discard the message. Codes expire after 20 minutes.
- **Sessions and MFA.** FastAPI verifies Argon2id password hashes and stores a digest of each opaque session token. The browser receives an HttpOnly cookie. Logout revokes the session. Follow `.env.example` for encrypted development storage and the [release guide](docs/release/RELEASE_README.md) for production MFA requirements.
- **Privacy.** Export and deletion requests require separate operator review. Approved profile downloads expire after 24 hours. Audit and run history are preserved pending an approved retention policy.

## Testing

Run these commands from the repository root after installing dependencies. The local runner needs `initdb`, `pg_ctl`, and `psql` on your path. Run as a non-root user and stop the development web server first. The runner creates a disposable PostgreSQL cluster, applies migrations, and removes the cluster afterward.

```sh
(cd apps/web && npx playwright install chromium)
.venv/bin/python scripts/check_local.py --browser --coverage
npm --prefix apps/web run build
```

| Check | Command or prerequisite |
| --- | --- |
| Backend only | `.venv/bin/python scripts/check_local.py --coverage` |
| UI with mocked responses | `npm --prefix apps/web run test:ui` |
| Built frontend with live API | After building, run `FRONTEND_DIR=apps/web/.next/standalone .venv/bin/python scripts/check_local.py --browser` |
| Deterministic vector search | Install pgvector for the test server, then run `TEST_PGVECTOR=1 .venv/bin/python scripts/check_local.py --coverage` |
| Local model integration | Install pgvector, Ollama, and the model required by `scripts/check_research.py`, then run `.venv/bin/python scripts/check_local.py --research` |
| Requirements traceability | Install Poppler's `pdftotext`, then run `.venv/bin/python scripts/validate_traceability.py` |

Backend coverage reports are written to `coverage.xml` and `htmlcov/index.html`. Playwright reports browser behavior separately. Use only disposable databases for direct integration and live browser tests.

## Troubleshooting

```sh
curl -fsS http://localhost:8000/api/v1/health/live
curl -fsS http://localhost:8000/api/v1/health/ready
```

| Symptom | What to check |
| --- | --- |
| API is live but readiness returns 503 | Verify database access, migration status, and `AUTH_THROTTLE_SECRET`. An unavailable Ollama service can return HTTP 200 with degraded status. |
| Login succeeds but the session disappears | Check the exact frontend origin, the runtime API URL, and cookie settings. Avoid mixing `localhost` and `127.0.0.1` in browser URLs. |
| Market is empty | Run the demo import against the same development database as the API, then select a workspace. |
| Jobs remain queued | Start the worker using the same database and service configuration as the API. |

Use `X-Request-ID` to find a request in structured API logs and `X-Correlation-ID` to connect related audit events. See the [recovery procedure](docs/release/RELEASE_README.md#fin-83-probe-and-recovery-procedure).

## Delivery

[GitHub Actions](.github/workflows/ci.yml) runs on pull requests, pushes to `main`, version tags, and manual requests. The required checks cover frontend tests and builds, backend migrations and tests, repository hygiene, dependency audits, browser journeys, and release packaging. Backend tests must meet a 90% combined line and branch coverage threshold.

Each successful release job verifies the archive checksum and rehearses database recovery before uploading the versioned application, build metadata, checksum, software bill of materials, and recovery report. The bundle contains the standalone Next.js server, FastAPI source, runtime lockfile, and migrations.

**Production deployment is a separate step.** Hosting, protected environments, secret management, TLS, database roles, backups, monitoring, and recovery objectives require operator configuration. Review the [release runbook](docs/release/RELEASE_README.md) and [readiness assessment](docs/release/phase-8-readiness.md) before activation.

## Documentation

| Location | Contents |
| --- | --- |
| [apps/web](apps/web) | Next.js dashboard, runtime configuration, and Playwright suites |
| [apps/api](apps/api) | FastAPI routes, worker, migrations, and backend tests |
| [scripts](scripts) | Database bootstrap, verification, packaging, and recovery tools |
| [Architecture](docs/architecture/README.md) | Components, API contracts, and design decisions |
| [Component phases](docs/requirements/component-phases.md) · [Implementation plan](docs/requirements/implementation-plan.md) | Delivery sequence, implemented capabilities, and open work |
| [Traceability matrix](docs/requirements/traceability-matrix.md) · [SRS addendum](docs/requirements/srs-addendum.md) | Requirement coverage and scope decisions |
| [Changelog](CHANGELOG.md) · [Defect registry](docs/release/DEFECT_REGISTRY.md) | Release history and known issues |

## Contributing

Use a short-lived branch and open a pull request with the change scope, relevant issue reference, test results, and known limitations. Request review and wait for the required checks. Keep the source documents in `Dcos/`, `Component_diagrams/`, and `Database/` read-only. Record decisions in `conversation.txt` and implementation evidence in `IMPLEMENTATION_STATUS.txt`.
