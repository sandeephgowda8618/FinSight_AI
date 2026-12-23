# Release 1 component delivery plan

Use this as the working sequence alongside the [capability inventory](implementation-plan.md). A phase ends at a usable component boundary. A single endpoint, screen or refactor is an internal checkpoint. These phases group the remaining work and existing capabilities by dependency. They carry different amounts of effort.

| Phase | Component and scope | Exit evidence | State |
| --- | --- | --- | --- |
| 1 | Platform, identity and operations. Sessions, MFA, recovery, workspace roles, diagnostics, migrations, worker and release packaging | Authentication recovery, membership isolation, worker recovery and rollback tests. Recheck independent sign-off in phase 8 | Local foundation available. External gates open |
| 2 | Document research. Private uploads and versions, long-document semantic indexing, recovery, hybrid retrieval, evidence verification and a repeatable evaluation set | Queue a long version, cancel and retry, verify no partial index exposure, search with filters, open the cited text and exclude stale or unauthorized evidence | [Verified locally within the stated scope](../architecture/document-indexing.md#reproducible-evaluation) |
| 3 | Market data and exploration. Provider adapter, instrument mapping, snapshot freshness, data quality, charts, comparisons, filtered exports and watchlists | Replay a fixture including missing and revised observations, reconcile exports and drill down from dashboard. External feed activation requires licensed access | [Verified locally on synthetic daily data](../architecture/market-explorer.md) |
| 4 | Portfolio and risk. Activity imports, valuations, reconciliation, allocation, scenarios, stress results, limits and exports | Reconcile cash, holdings and benchmark on dated fixtures, test unsupported assets and reproducible stress outcomes | [Verified locally on synthetic USD histories](../architecture/portfolio-risk.md) |
| 5 | Strategy lab and automation. Screens, strategy rules, signals, scheduled workflows, position and exit rules, walk-forward evaluation and paper research | Reproduce versioned runs with costs, no future inputs, failure recovery and alert isolation. Keep live order execution disabled | [Verified locally on synthetic paper strategies](../architecture/strategy-library.md) |
| 6 | Analyst and knowledge management. Collections, richer document metadata, cited conversations, deterministic tools, approved workflow templates and analyst feedback | Verify citations across revisions, permission revocation, insufficient evidence, model outage and history. Gate new connectors and OCR on safe processing | [Verified locally for private collections and two market tools](../architecture/analyst.md) |
| 7 | Reporting, account controls and governance. Saved analyses, report rendering, exports, notification preferences, operator-reviewed privacy requests and retention | Reproduce reports, validate export and approval boundaries, and preserve audit and run records until a retention period is approved | [Verified locally for the stated reporting and account scope](../architecture/report-controls.md) |
| 8 | Product integration and release. Cross-component dashboard, accessibility, performance, threat review, file scanning, backup and restore, observability and release gates | Verify the integrated user journeys and recovery drills, reconcile remaining SRS coverage and collect independent release evidence before activation | [Local integration and recovery verified](../release/phase-8-readiness.md). Production gates open |

## Delivery rule

For each phase, review the SRS, technical plan, component companion, schema and API contracts. Identify the bounded workflow and its exclusions. Build storage, service, worker where needed, UI and recovery together. Exercise permissions and failure paths alongside the normal user path. Update architecture, test traceability, status, decision log and release notes, then repeat the integrated build and package checks. Record specific open dependencies separately. Do not mark a full SRS domain complete on local demo evidence alone.

Phase 2 targets the existing supported formats and local provider. File-size controls, production upload denial, the operator privacy policy and the optional pgvector installation remain in place. This phase does not add external ingestion, production file scanning or general model certification.

## Next component boundary

Phase 8 local integration covers workspace continuity, keyboard navigation, rollback, synthetic restore and health recovery. See the [release review](../release/phase-8-readiness.md) for evidence and exclusions.

The next bounded engineering component is document quarantine and scanning. Cover upload isolation, scan outcomes, retry and timeout handling, authorized retrieval, worker recovery and operator evidence. Keep production ingestion disabled pending independent scanner and infrastructure validation. Continue tracking the remaining capability gaps and release approvals separately.
