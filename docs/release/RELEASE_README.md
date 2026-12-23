# FinSight AI release bundle

This bundle is built by `.github/workflows/ci.yml` after the frontend build, backend dependency/migration/tests, and repository hygiene jobs pass. It is an application package, not a deployment. The repository has no approved hosting target or production environment configured.

## Identify and verify a release

CI archives are named `finsight-<version>-<12-character-commit-prefix>.tar.gz`. A local bundle without a source commit is named by version and records a null commit SHA; do not promote such a worktree package as a committed release. `RELEASE-METADATA.json` records the version, full Git commit SHA when available, application entry points, included migration names, and dependency inventory counts. A sibling `.build-info.json` records the UTC packaging timestamp and archive checksum; the `.sha256` file contains the checksum independently. Accompanying each release artifact is a CycloneDX 1.5 JSON Software Bill of Materials (SBOM) named `finsight-<version>-<12-character-commit-prefix>-sbom.json`, also bundled inside the tarball as `SBOM.json`. Release notes and version history are captured in `CHANGELOG.md` at the project root and mirrored in the package. Defects discovered and fixed are catalogued in `docs/release/DEFECT_REGISTRY.md` with explicit regression test linkages. Verify before extracting:

```sh
sha256sum --check finsight-<version>-<12-character-commit-prefix>.tar.gz.sha256
tar -tzf finsight-<version>-<12-character-commit-prefix>.tar.gz
```

On macOS, use `shasum -a 256` and compare its output with the `.sha256` file.

## Configure and start

Extract the verified archive into a new, versioned release directory. Install a supported Node.js 22 runtime and Python 3.12 runtime. Configure the frontend process with `API_BASE_URL=https://<api-origin>` and the backend process with `DATABASE_URL`, `WEB_ORIGIN`, `SESSION_TTL_MINUTES`, `COOKIE_SECURE=true`, `APP_ENV=production`, `AUTH_THROTTLE_SECRET`, `AUTH_LOGIN_MAX_FAILURES`, `AUTH_LOGIN_WINDOW_SECONDS`, and `AUTH_LOGIN_BLOCK_SECONDS`. Generate a unique random `AUTH_THROTTLE_SECRET` of at least 32 bytes and keep it in the deployment secret manager. Rotating this secret changes throttle identifiers and makes existing throttle buckets inaccessible. Values containing credentials belong only in the deployment secret manager. Set the web origin exactly to the browser-facing frontend origin; terminate TLS at an approved proxy/load balancer and forward HTTPS safely.

For the frontend, from the extracted bundle root:

```sh
cd frontend
HOSTNAME=0.0.0.0 PORT=3000 node server.js
```

For the backend, from the extracted bundle root, create a virtual environment and install the bundled pinned runtime requirements:

```sh
cd backend
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.lock
python -m uvicorn app.main:app --no-access-log --host 0.0.0.0 --port 8000
```

Run migrations separately with a migration-owner role only after reviewing the target, backup and recovery procedure. From the extracted backend directory run `python -m app.migrate` on an empty or ledger-managed database. An existing installation without the ledger requires schema reconciliation by its owner. Never stamp history without verifying the installed SQL. Runtime and migration roles must remain separate.

Run `python -m app.operations --watch` as a separate supervised worker with runtime privileges. Configure `OLLAMA_BASE_URL` and optional comma-separated `OLLAMA_ALLOWED_ORIGINS` to match the API worker configuration. Only operator-allowlisted origins are eligible. Model diagnostics use a fixed short prompt and never use user documents. Start a new diagnostic only with a new idempotency key. Recovery reclaims unfinished attempts after 60 seconds and stops after three attempts. Delays are one and two seconds. Check the job, steps and audit log after an outage before submitting again. A late response cannot overwrite a newer attempt. A retry may repeat a read-only provider call.

Production invitations and password recovery require `SMTP_HOST`, `SMTP_FROM`, optional `SMTP_PORT` (465), and if required `SMTP_USER` and secret-injected `SMTP_PASSWORD`. Use an approved SMTP service with implicit TLS. Test delivery and undeliverable mail handling before opening onboarding. The private local test mailbox is disabled in production. A 202 response acknowledges a request only.

## Retention and independent review

Personal data exports and deletion requests require explicit confirmation and a separate platform administrator decision. Review legal holds, shared ownership, copied records and backups first. Approval permits the requester to download a scoped profile-v1 export for 24 hours. Broader fulfillment and deletion require operator action under the approved data policy. Until durations are approved, preserve execution summaries, detailed events and immutable audit history. Review access to each separately. No automatic purge is enabled.

## Promotion and rollback

Retain each verified archive, checksum, metadata, migration result, smoke-test report, and deployment record. Promote the same versioned bundle through environments; configure `API_BASE_URL` and backend settings per environment at runtime. Record which artifact version and full commit SHA is active.

To roll back application code, stop the affected processes and point the deployment supervisor to the previous known-good versioned release directory by its metadata version and commit SHA. Verify its checksum before reuse, start it with the appropriate environment configuration, then run the deployment's readiness and authentication smoke checks. Keep the database at its current migrated version unless the migration has a reviewed, tested, explicitly approved down migration. Do not restore an older application against a schema it cannot safely read.

Database migration policy for safe application rollback:

1. Prefer additive expand migrations that preserve existing columns/records and remain compatible with both old and new application versions.
2. Deploy code that can operate with both schema shapes before any contract/removal migration.
3. Delay destructive or incompatible schema changes to a separately reviewed maintenance window after backup and restore validation; document a forward-fix or recovery strategy and owner.
4. Never run the optional trading schema in Release 1. Never automatically reverse a migration as part of application rollback.

## Deployment prerequisite

Before deployment is automated, the deployment owner must choose the hosting target and staging/production topology, configure protected environments and secret references, establish TLS and database network policy, define migration ownership, backups/RTO/RPO, monitoring/readiness, and approval gates. No deployment target or credentials are configured by this repository task. No deployment has been performed.

## MFA production readiness limitation

The selector supports OpenBao with `APP_ENV=production`, `MFA_SECRET_STORE_BACKEND=openbao`, an HTTPS `OPENBAO_ADDR` and a protected `OPENBAO_TOKEN_PATH` or secret-injected `OPENBAO_TOKEN`. Configure `OPENBAO_CACERT` and `OPENBAO_MOUNT` as needed. Fake and encrypted-file stores are limited to tests and development respectively. Verify connectivity, least-privilege policy, token rotation, recovery and MFA sign-in against the intended service before release. Local tests alone do not establish production readiness.

## FIN-83 probe and recovery procedure

Use GET /api/v1/health/live for process liveness and GET /api/v1/health/ready for traffic readiness. Probe every ten seconds with an eight-second client timeout. Both endpoints are public and uncached. Each worker allows 60 requests per client address per path per minute. Respect Retry-After on 429. Coordinate aggregate limits at the deployment edge if multiple workers or shared proxies are used.

1. If liveness fails, check the process supervisor, listener and network path. Restore the process before investigating dependencies. Avoid restart loops on dependency failure.
2. On readiness 503, drain the instance. Verify login throttle settings, database connectivity and read permissions for the application migrations using the deployment role. Check the migration history before applying any reviewed outstanding changes. Never rerun the development bootstrap against a populated database. Restore the last working configuration or compatible release if needed.
3. For HTTP 200 with degraded status, keep authentication online. Check the configured Ollama origin and service separately. Restore the service and confirm that the next response reports available. An unconfigured origin means inference has not been checked. Model availability, OpenBao access and database writes need separate release checks.
4. Confirm readiness and a synthetic sign-in before restoring traffic. Record timestamps, request IDs, observed status and recovery actions without credentials.

On 2026-12-20 a temporary PostgreSQL 17 cluster and a private loopback Ollama child process exercised ready, degraded after shutdown, and ready after restart. The drill used no inference or model download. Repeat with `TEST_LOCAL_OLLAMA=1 .venv/bin/python scripts/check_local.py` from the checkout with Ollama installed. This drill does not certify hosted rollback.

## Request log verification

Keep Uvicorn access logging disabled as shown in the startup command and release metadata. Collect the application's JSON events from stderr. Filter by the server-generated request ID and confirm the status, route template and outcome. Use the correlation UUID to locate related authentication audit events. Treat correlation IDs as untrusted labels, never as authorization evidence. Verify reverse proxy, server error and hosted collector policies separately before deployment. Do not include raw URLs, query parameters, tokens, cookies or request bodies in incident reports.

Run `.venv/bin/python -m pytest -q apps/api/tests/test_request_logging.py` from the checkout. The local server test checks combined output from real HTTP success and validation failure responses.

## Synthetic database recovery

From the matching source checkout, use Python 3.12 with the locked API dependencies, the project Node version and PostgreSQL server and client binaries on PATH. Verify the release checksum against a trusted source before extraction. Run as an unprivileged user on a Unix host.

```sh
python scripts/rehearse_recovery.py /path/to/extracted/finsight --output recovery.json
```

Add `--vectors` on a host with pgvector installed. The script builds two temporary local clusters, ignores the configured database URL, compares public table rows after restore and re-migration, exercises authenticated requests, temporarily renames a required table in the disposable target and verifies health recovery. Successful runs write timings and counts. Discard any older receipt after a failure. The archive and test credentials are temporary. This does not test production backups, permissions, external files, encryption keys or point-in-time recovery.
