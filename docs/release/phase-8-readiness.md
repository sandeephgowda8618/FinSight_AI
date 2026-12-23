# Phase 8 integration and recovery review

Local rehearsal on 2026-12-23. Production activation remains blocked. The [capability inventory](../requirements/implementation-plan.md) tracks the remaining application work. This review covers the integrated paths below.

## Dashboard decisions

One signed-in dashboard holds one workspace ID in React state for alerts, watchlists and the analytics sections, including documents and research. On first use the dashboard takes the first accessible workspace. Each section fetches current memberships on mount and Refresh. A missing selection requires an explicit choice before mounting a workspace view. An empty list or failed request prevents access. The API still authorizes each operation. Reloading the entire browser page or signing out clears the in-memory choice. Workspace administration retains its own management controls.

Keyboard users can skip to the page heading. Section changes update focus and the document title. On narrow screens the navigation scrolls horizontally. A summary failure or loss of configuration rights closes Administration, removes the previous summary and returns the operator to Overview. Refresh can recover access. Existing sessions do not receive push notifications of membership changes.

## Evidence and limits

The local package is `finsight-0.1.0-integration-demo.tar.gz`. Its SHA-256 is `2af11f0b06929d2014649f6e501e334dbb92df9eaee0f4bc9e09048b3a2b0c99`. It has no commit SHA. A local checksum verifies the file against this rehearsal. Require a reviewed CI revision and independent provenance checks before release.

| Recovery run | Public tables | Rows | Dump | Restore | Dashboard API p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Standard | 100 | 609 | 54 ms | 162 ms | 10.74 ms |
| Optional pgvector including synthetic probe | 102 | 610 | 47 ms | 163 ms | 9.89 ms |

Follow the [runbook](RELEASE_README.md#synthetic-database-recovery). Each run builds a private source and target, seeds a test login, market snapshot, audit and run records, then changes the source after backup. The restored data must match the pre-change snapshot by table count, row count and ordered row digest after migration replay. The negative checksum test changes a byte. The authenticated dashboard sample uses 20 requests over four workers with distinct request IDs and correlation headers. Removing a required table from view produces readiness 503 while liveness remains 200. Restoring the table recovers readiness 200. The package also passed switching to report-demo and back on the migrated database.

The CI package job runs the standard drill before artifact upload. Local verification does not establish hosted CI results. The synthetic workload omits production volumes, privileges, sequence state validation, external storage, key recovery and point-in-time restore. Establish backup ownership, retention, encryption, recovery objectives and measured recovery on production-like infrastructure.

## Remaining release gates by component

| Area | Local evidence and threat addressed | Open before claiming coverage |
| --- | --- | --- |
| Identity and workspaces | Browser tests switch teams and simulate missing membership. API document tests remove a member and deny search. | Independent access review, real mail and secrets infrastructure |
| Document intake | Production-mode capability and upload tests deny ingestion with HTTP 403. | Maintain denial until quarantine, scanning, timeout handling and operational review are verified. OCR remains open. |
| Market and portfolio | Reproducible synthetic daily observations, private USD calculations and scenario checks | Licensed feed, sector and currency coverage, reconciliation against approved datasets |
| Strategies and analyst tools | Read-only simulations, scheduling, citations and local provider tests | Broader evaluation, workflow authoring and provider qualification. Trading stays disabled. |
| Reporting and privacy | Account tests cover reviewed downloads, expiry, isolation and preserved records. | Full fulfillment process, approved retention and legal hold policy. Preserve audit and run history. |
| Integrated service | Chromium journeys, degraded dependency handling, request tracing and database recovery | Assistive technology and cross-browser review, realistic sustained load, monitoring and incident response, dependency and threat review, protected release approval |

## Packaged regression results

The isolated Node 22 production build and extracted application passed 29 migration checks, 264 backend tests with 37 warnings and 91% coverage, eight UI tests and two Chromium workflows. The browser dashboard p95 was 42 ms over 20 local reloads. The browser sample includes layout and rendering, unlike the API measurements above. Logs and receipts are under `tmp/integration-*` in the local workspace.
