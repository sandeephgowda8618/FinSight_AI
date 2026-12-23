# Sprint 1 engineering review · 20 December 2026

## Goal and decision

Deliver a locally testable identity, configuration, observability and release foundation for read-only financial research. Scope follows the 23 Sprint 1 entries in the four-sprint source plan. The [story register](traceability-stories.csv) gives the keys and acceptance criteria. [Test execution](../../SPRINT_1_TEST_EXECUTION_STATUS.txt) retains earlier results and the current rollup. No release, deployment, Jira transition or sprint acceptance was performed.

The engineering review accepted the passing behaviors below as local evidence. Keep final sprint acceptance open. No prior or missed team meetings are inferred. The Jira board, issue owners and the earlier empty-sprint discrepancy could not be verified in this session. Planning priorities were execution durability, identity and privacy, dashboard workflows, then release verification. Only one implementation area was taken through review at a time.

| Story | Demonstrated change | Outstanding gate or limitation |
|---|---|---|
| FIN-13 | Administrator invitation, private test delivery, expiry, recovery and password change | Commission production email |
| FIN-15 | Session and permission checks, isolated workspaces, protected operations | Recheck new roles whenever a feature is added |
| FIN-14 | Audit, throttling, authenticator challenge and session termination | Live production OpenBao verification |
| FIN-16 | Owner-only read-only connections and trading exclusion | Trading remains outside Release 1 |
| FIN-17 | HTTPS loopback drill, login latency and keyboard focus | Hosted TLS configuration and wider accessibility review |
| FIN-25 | Responsive overview, personal counts, outage and freshness states | No market feed, so freshness remains unknown |
| FIN-55 | Durable execution records, filtered events, stable pagination and refresh | Preserve records until retention periods are approved |
| FIN-57 | Ollama discovery, inference controls, default activation and rollback | Real connection tested with no models, inference tested with deterministic substitutes |
| FIN-61 | Model validation, audit, opaque provider secret references and index compatibility contract | Live index validation awaits ingestion |
| FIN-63 | Profile-only credentials, one-time display, revocation, requests and independent review | Operator handles approved requests under retention policy |
| FIN-65 | Self-only profile, persistent session time zone, membership limits, scoped audit, confirmation | No automatic erasure or ownership transfers |
| FIN-2 | Fresh locked installs and eleven migrations on an isolated candidate checkout | Repeat from an unchanged default-branch clone after integration |
| FIN-73 | Existing CI gates retained and shared migration runner wired in | Historical PR evidence only for hosted gates |
| FIN-74 | Local versioned archive, checksum, environment change, rollback and restoration | Commit-bound artifact and hosted release gates |
| FIN-75 | API, storage, contract and repeatable browser regression suites | Later parser and retrieval integrations pending |
| FIN-76 | Backend statement and branch coverage with follow-up below | No browser source coverage percentage |
| FIN-77 | Ownership, rejection, secret omission and defensive boundary tests | Current CI security gates and live ingestion checks pending |
| FIN-78 | Updated runtime documentation, permissions, examples and ADR 0006 | Future contracts remain in original design pack |
| FIN-79 | Source inventory and offline validation across 409 requirement rows | Product owner disposition of unmapped requirements remains open |
| FIN-80 | This planning record, engineering demo and retrospective | Team review, live sprint membership and acceptance unverified |
| FIN-81 | Dependency inventory, SBOM, defect links, changelog and baseline | Candidate has no assigned source commit |
| FIN-82 | Dependency declarations, data rights constraints and usability review | Independent reviewer and distribution decision pending |
| FIN-83 | Liveness, readiness, structured logs, retry budget and lease recovery | Production alerting and workload-specific drills remain operational work |

## Demo and verification

The local candidate used a clone of edbc2cc with the current changes overlaid. Python 3.12.8 and Node 22.24.0 installed the locked dependencies in isolation. The compiled standalone frontend and API were exercised against fresh PostgreSQL 17 on a private Unix socket. Two live Chromium workflows cover sign-in, failed login, protected access, dashboard, workspaces, provider secret omission, privacy review submission, sign-out and administrator discovery during an outage. Seven UI tests use controlled responses. The opt-in backend run used private Ollama shutdown and restart, an ephemeral TLS certificate, synthetic identities and private test mail. No live provider data, inference downloads or production credentials were used.

- Backend 217 passed with 37 warnings. Web 7 UI and 2 live browser tests passed. Coverage measured 1,682 of 1,889 statements and 334 of 452 branches, or 89.0% and 73.89%. Follow-up for engineering includes SMTP errors, worker shutdown and unusual provider responses. Deprecation warnings include TestClient and per-request cookie usage. Review these before changing the test client stack.
- Reference performance is single-client and warm. No external identity provider. Twenty successful FastAPI test-client sign-ins with Argon2 and PostgreSQL followed one warm-up. Twenty authenticated Chromium reloads measured navigation through dashboard freshness render. Nearest-rank p95 was 30.2 ms and 43 ms respectively, below 2,000 ms locally. Viewports were 375, 768 and 1366 CSS pixels wide. These results do not establish a production load capacity.
- Login milliseconds in order were 29.7, 29.5, 29.3, 29.8, 29.8, 30.3, 30.0, 29.3, 29.5, 29.9, 30.0, 30.0, 30.0, 30.1, 29.9, 30.2, 29.9, 29.9, 29.9, 29.8.
- Dashboard milliseconds in order were 44, 41, 41, 41, 41, 40, 41, 41, 41, 40, 40, 40, 40, 41, 41, 41, 43, 40, 39, 40.
- The local process switch used the checksum-verified earlier 0.1.0-local archive. Candidate readiness, runtime API configuration and anonymous session rejection passed. The old bundle lacks a readiness endpoint, so rollback used application startup, runtime configuration and session denial. Restoring the candidate repeated readiness without reversing schema changes.

Reproduce with the prerequisites in the [README](../../README.md), an installed Ollama executable and the following commands.

```sh
npm --prefix apps/web run build
TEST_LOCAL_OLLAMA=1 E2E_PERFORMANCE=1 FRONTEND_DIR=apps/web/.next/standalone .venv/bin/python scripts/check_local.py --browser --coverage
.venv/bin/python scripts/validate_traceability.py
.venv/bin/python scripts/package_release.py --frontend-dir apps/web/.next/standalone --version 0.1.0-sprint1-test
.venv/bin/python scripts/rehearse_release.py /path/to/extracted/candidate/finsight /path/to/extracted/previous/finsight
```

Use trusted, checksum-verified extracted bundles only. The rehearsal starts local processes in a new disposable cluster. It does not deploy a service.

## AI assistance, licenses and rights

Codex drafted and exercised these changes. The local review checked ownership, confirmation, failure paths, output omission, migration replay and role restrictions. AI-assisted output still needs independent review by the engineering owner. The keyboard check found lost submit focus and the fix passed a repeat test. The review does not certify WCAG conformance.

The [runtime inventory](../quality/runtime-licenses.csv) records declarations from the pinned Python distributions and npm lock metadata for 80 runtime entries, including platform variants. The release owner should check distribution contents, preserve license and notice files and review bundled native components, including Psycopg and its binary package, with the licensing owner before redistribution. The inventory and SBOM are engineering records, not legal clearance. No model weights, exchange data or paid feed rights are assumed. The product owner must record the selected model license, provider entitlement, redistribution terms and retention rights before enabling those sources.

## Retrospective

The first migration walkthrough exposed a mismatch between development and CI. Shared setup and checksum verification now exercise both paths. The next review should require a fresh checkout test for each migration change and compare current results with the tracking registers before marking a story ready. Keep future dashboard activity separate from live financial data until a trusted source and timestamp exist.
