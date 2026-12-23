# Screen alerts and scheduled scans

Apply migrations through 0029, [load the demo](market-watchlists.md) and [save a screen](screening.md). In Screening, review the **saved** version and its conditions below the editor. Choose manual runs only, every 15 minutes, hourly or every 24 hours. Create alert enables the rule. Run screen to check it immediately. With a minimum close of 100 USD only DEMOA matches the fixture.

Open Overview and select the same workspace. Expand the notification to see thresholds, observations, data timestamp and snapshot. Mark read records the read time and acknowledges that alert event. Signals have their own acknowledgement state. The dashboard shows up to 100 notifications with unread items first, four recent signals, active rules and stale version warnings. Refresh to check for new activity. No email, push messages, external webhook or order is sent.

## Scheduling

The existing operations worker handles diagnostic jobs, due screens and [strategy monitors](strategy-library.md). Use the same local database configuration as the API. From the project root run the following in a separate terminal.

```sh
. .venv/bin/activate
cd apps/api
python -m app.operations --watch
```

Without --watch the worker drains currently due work and exits. Creating a schedule does not start a worker. A due time indicates eligibility. The first scheduled scan is one interval after configuration. A stopped worker leaves overdue work pending. On restart the worker runs one scan per overdue schedule and calculates the next time from that scan. Missed intervals are not replayed. Intervals are elapsed minutes in UTC. The UI displays local time.

A worker locks a due schedule with SKIP LOCKED, verifies active ownership and permissions and runs the same screen logic used for a manual request. Execution, screen results, signals, matched events, inbox records, workflow history and next due time commit together. A rejected scan, such as one for a disabled owner or missing data snapshot, pauses the schedule and writes an audit entry. Unexpected database errors roll back the transaction. Review the worker failure before restarting it.

Change the frequency and select Update alert to reschedule. Clear Enable alert and update to disable notifications and scheduled scans. Manual runs only keeps notifications enabled. A screen edit creates a new version. The old rule stops matching and its scheduled job pauses when next claimed. Create a new alert for the revised version. Each match can notify once per alert, instrument and snapshot. The fixed demo will continue producing screen runs and signals on a schedule, even when no new notification is due. Disable unused schedules to avoid unnecessary retained history.

## API

Send the signed-in session and workspace_id query parameter under /api/v1. All actions require active workspace access and market.read. Alert configuration checks alerts.manage, workflows.schedule, screens.read, screens.run, signals.run and notifications.read. Only the owner can configure the rule or read its inbox.

| Endpoint | Contract |
| --- | --- |
| POST /alerts | Supply screen_id, current version and minutes (0, 15, 60 or 1440). Returns alert_id and workflow_id. Duplicate version returns 409 |
| GET /alerts | List rules with enabled, stale, frequency and last and next scheduled scan fields |
| POST /workflows/{workflow_id}/schedules | Supply enabled and minutes. A stale version cannot be re-enabled |
| GET /notifications | Return private screen-match notifications with saved rule and observation evidence |
| POST /notifications/{notification_id}/read | Return the first read time, including on retries |

Schedules support screen alerts and [watchlist research workflows](workflows.md). General workflow authoring, arbitrary calendar expressions and external delivery remain open.
