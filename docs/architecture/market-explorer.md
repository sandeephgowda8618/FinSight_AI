# Market ingestion and exploration

Apply migrations through 0029 and [load the local sample](market-watchlists.md). Run the import again after upgrading an older database to populate the feed history. This shared research fixture is the only supported source.

## Reproduce a dated view

Open Market in a workspace. Select a snapshot, filter daily movers and choose DEMOA. Apply 5–6 January 2026 and export the displayed bars. Expect two UTC records with the displayed closes, indicators, source and snapshot ID. Indicators use earlier observations for warm-up. DEMOB's zero volume is valid. DEMOC has no series and must stay unavailable. Use the snapshot selector to revisit a superseded version. The selector lists up to 50 versions. Provider health is current even when viewing an earlier snapshot.

## Ingestion and recovery

The adapter supplies two 90-session series at 21:00 UTC with raw USD prices in cents. Validation rejects unknown symbols, unexpected times, missing or duplicate sessions, incompatible units and invalid OHLC or volume. A transaction lock serializes imports. Successful runs store accepted payloads and fingerprints. Version 3 fingerprints the ordered observations. A correction preserves the previous snapshot and records lineage. Replaying identical content reuses its snapshot, including when returning to a superseded version.

After a failed fetch or validation, inspect the failed run and quality issue. The last good snapshot stays readable with degraded provider health. Failed runs retain counts and an error code. Retry with a new reference after fixing the local source. Reuse the same UUID for a transport retry. **Verify snapshot** checks the accepted records and their hashes against snapshot content and separately validates stored bars. A mismatch is audited. Preserve the affected run for investigation. Verification never rewrites historical rows.

## API under /api/v1

Supply workspace_id and a signed-in session. Workspace membership and operation permissions apply on the server.

- GET /market/overview accepts optional snapshot_id. GET /instruments/{id}/bars supports format=csv with a pinned snapshot_id, start, end and period. Export requires datasets.export and is audited.
- GET /market-data/providers, /market-data/source-registry, /market-data/ingestion-runs, /market-data/ingestion-runs/{run_id} and /data-quality/issues expose operational evidence.
- POST /market-data/ingestion-runs/{run_id}/reconcile requires market-data.reconcile for a completed run. Inspect raw_verified and bars_verified when verified is false.
- POST /market-data/ingestion-runs takes a JSON reference UUID. Shared replay requires market-data.ingest, platform administration and step-up controls in an allowed local environment.

No live provider, intraday feed, scheduled refresh, trading calendar, corporate action adjustment or production data entitlement is included.
