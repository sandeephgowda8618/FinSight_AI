# Instrument directory and personal watchlists

FR-P2-21, FR-P2-22 and FR-P9-16. Apply migrations through 0029 with the normal bootstrap. A fresh database has no prices. For a **local development database only**, run from the repository root after configuring DATABASE_URL.

```sh
(cd apps/api && APP_ENV=development ../../.venv/bin/python -m app.demo_market)
```

Select Workspaces to create a workspace if needed. Open Watchlists, choose the workspace, create a list and search for a name or symbol. Try DEMOA for a rising close, DEMOB for zero volume and DEMOC for a missing quote. Manage opens rename and deletion controls. Moving a list changes only your order.

## Data boundary

The internal fixture contains fictional USD observations for 90 synthetic weekdays ending 6 January 2026. Holidays are not modeled. Local import takes a transaction lock and identifies this version by source and content hash. An identical replay returns the original snapshot. Database constraints enforce valid price ranges, nonnegative volume and unique daily observations. The snapshot becomes current in the same transaction. Only the predefined sample is supported. There is no scheduled ingestion, paid connection, third-party data, real-time pricing or trading. Run the same command to upgrade a two-day fixture. [Version 3](market-explorer.md) reuses existing active instrument IDs and supersedes the earlier snapshot while preserving historical records.

All active workspace members with market.read can see the shared sample directory. Personal lists require active membership and the corresponding watchlists.read or watchlists.write permission. Listing or adding instruments also requires market.read. Ownership comes from the session. Mutation audit records remain after list deletion. Revoking source access hides observations. Missing prices and changes remain null.

The latest valid raw daily close minus the previous available valid close in the same snapshot gives the change. Percentage change divides that difference by the previous close and multiplies by 100. Decimal values travel as strings. The UI rounds prices and changes to two decimals. Source, UTC bar time, freshness and snapshot ID are displayed alongside available quotes. The Overview live feed indicator remains disconnected.

## API

Use the prefix `/api/v1` and required query parameter `workspace_id` for all paths. UUIDs identify lists and instruments.

| Method | Path | Behavior |
|---|---|---|
| GET | /instruments | Optional q searches symbol and name. Returns up to 50 supported demo instruments. |
| GET | /watchlists | Ordered personal lists with items and available quotes |
| POST | /watchlists | Supply name. Returns 201. |
| PATCH | /watchlists/{id} | Supply name or zero-based display_order or both |
| DELETE | /watchlists/{id} | Remove the owner's list and memberships. This extends the catalog to satisfy FR-P2-21. |
| POST | /watchlists/{id}/items | Supply instrument_id |
| DELETE | /watchlists/{id}/items/{instrument_id} | Stop tracking one instrument |

Edits and removals return 204. Conflicts return 409 for duplicate list names and duplicate instrument membership. Unknown or foreign lists return 404. Workspace access failures return 403.

## Chart drill-down

Select Chart beside a tracked symbol. The daily line connects raw closes. Candlesticks use the fixture's open, high, low and close. After the first observation, each synthetic open equals the previous close. Select a date with the keyboard or point at a bar to inspect values. Only the daily interval is available.

GET `/api/v1/instruments/{instrument_id}` returns the supported instrument profile. GET `/api/v1/instruments/{instrument_id}/bars` returns ascending daily observations with decimal strings, source and snapshot identifiers. Both require workspace_id and market.read. Optional start and end dates are inclusive UTC dates. Omit both for the full sample. Unsupported intervals and reversed ranges return 422. Empty ranges return an empty array.
