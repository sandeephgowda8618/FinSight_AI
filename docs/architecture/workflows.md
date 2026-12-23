# Watchlist research workflows

Apply all 29 numbered migrations and [load the demo](market-watchlists.md). In Watchlists, create a list and add DEMOA. In Screening, save a rule with a minimum close of 1 USD. Open Workflows in the same workspace. Name a workflow, select the list and rule, and leave the frequency on Manual only. Create the workflow and select Run workflow.

The digest shows DEMOA as the only match even though DEMOB also meets the price threshold. Open Overview for the private alert. Add DEMOB to the list, run again and compare the two executions in Workflows. The first digest retains DEMOA alone. The second contains both instruments and creates a new notification only for DEMOB.

## What runs

The published template has three fixed steps. It reads the owner's current synthetic watchlist, evaluates the pinned screen version and saves a ranked digest. Match signals and notifications are limited to watchlist members. Each workflow has its own deduplication scope per instrument and snapshot. Running a screen separately does not trigger the watchlist workflow. Notifications stay inside the application.

A successful run stores the membership, observed date, snapshot, conditions, matched values, missing symbols and source screen run ID. Partial means at least one member lacked requested data. The history view lists the most recent 50 runs, including manual and scheduled executions. The same workspace's other users cannot inspect or execute the workflow.

Use Update schedule to enable or disable a workflow or change its frequency. Automatic runs need the [operations worker](alerts.md#scheduling). A changed screen version, missing watchlist or empty list fails input validation. The failed run is retained and a scheduled attempt pauses. An empty list can be repopulated before resuming. Publish a revision with available sources after deleting the list or editing the screen. A permission denial blocks execution before accessing protected results. No fallback to a broader universe occurs.

## HTTP contract

All endpoints use the authenticated session and workspace_id query parameter under /api/v1. Workspace roles receive workflows.read, workflows.write and workflows.run in migration 0023. Creation and execution also enforce the underlying screen, schedule, alert, signal, market and watchlist permissions.

| Route | Behavior |
| --- | --- |
| POST /workflows | Publish a named workflow with name, watchlist_id, screen_id, version and minutes (0, 15, 60 or 1440). Returns workflow_id and alert_id |
| GET /workflows | List private watchlist workflows with status, current source availability and scheduling fields |
| POST /workflows/{workflow_id}/runs | Submit a UUID reference. Returns workflow_run_id and status. Reuse the same reference on retry to recover the existing outcome |
| GET /workflows/{workflow_id}/runs | Read recent digests, including execution and version IDs, trigger type, timestamps and failure details |
| POST /workflows/{workflow_id}/schedules | Supply enabled and minutes. Zero minutes enables manual execution only when enabled is true |

This release supports one deterministic template. Model prompts, collection retrieval, arbitrary tools and external delivery remain outside this increment. No real orders are submitted.

## Preview and publish revisions

Choose Test configuration before creating a workflow, or Test revision in the existing workflow editor. Both use the current members, the selected screen and the same synthetic price calculation as a normal run. A preview returns matches, missing symbols and the evaluated snapshot without saving a workflow, execution, screen result, signal or notification. Membership and data can change between preview and execution.

Select a replacement watchlist or screening rule and choose Publish version. The server locks the current schedule and checks the version the editor loaded. A stale publication returns 409. Refresh the workflow before retrying. Future runs use the new sources. The frequency, next due time, paused state and enabled setting stay unchanged. If a schedule paused after a failed run, review it and select Update schedule to resume. A new version has its own notification deduplication scope.

Expand Version history to review previous rule thresholds, screen version and watchlist. Restore version as new publishes the old source references as another numbered version. It revalidates access and availability. Missing watchlists, empty lists or replaced screen versions cannot be restored directly. Choose an available replacement instead. Restoration uses current watchlist members. Completed runs retain their captured inputs and results.

Select Refresh executions to reload the latest 50 records. The monitor shows failed and partial counts, trigger type, timestamp, measured duration, workflow version and run ID alongside the digest. Synchronous scans appear after commit. This view does not stream progress or estimate remaining time.

| Route under /api/v1 | Contract |
| --- | --- |
| POST /workflows/preview | Supply watchlist_id, screen_id and the saved screen version in version |
| GET /workflows/{workflow_id}/versions | Read published versions in descending order with current source availability |
| POST /workflows/{workflow_id}/versions | Supply the preview fields and expected_version_id from the current workflow. To restore, use a prior version's rule fields with the current expected_version_id |
| GET /workflows/{workflow_id}/runs | Each row includes version_number, started_at, finished_at and duration_ms |

Version records reuse the workflow schema introduced in 0022 and 0023. No additional migration is needed.
