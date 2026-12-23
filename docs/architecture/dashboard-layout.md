# Personal dashboard layout

FR-P2-36 uses the dashboard component, FastAPI and PostgreSQL. Apply migration 0012 before starting the API. No provider or worker is required. The selector chooses the layout workspace only. Existing counts remain personal and service status remains shared.

GET `/api/v1/dashboard/widgets?workspace_id=<uuid>` requires dashboard.read. An active member receives the four default widgets at version zero until the first save. A saved empty list intentionally hides the metrics. Activity and service timestamp remain visible.

PUT `/api/v1/dashboard/layout` requires dashboard.write. Send the version returned by GET. A sample first save follows.

```json
{
  "workspace_id": "08acb6bb-a612-45a1-b3d6-496b71057348",
  "version": 0,
  "widgets": [
    {"key": "runs", "wide": true},
    {"key": "market", "wide": false}
  ]
}
```

The server derives the owner from the session and checks active membership and workspace role permissions on every request. Each of database, model, market and runs can occur once. Array order sets display order. Wide cards span two grid columns. Saving replaces the owner's default widgets, increments the version and records dashboard.save in one transaction. The response contains the saved layout. A stale version returns 409. Reload before reapplying edits. Invalid widgets return 422. Inactive or unauthorized members receive 403.
