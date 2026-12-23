# Private reports, notifications and reviewed downloads

Apply migrations through 0029. This phase uses private research and synthetic portfolio data. Account downloads and report downloads have separate authorization paths.

## Saved analyses

In Research, [save a conversation brief](research-conversations.md) with evidence or a calculation. In Performance, [open a saved stress run](portfolio-risk.md), enter a report title and choose **Save risk report**. Reopen either document in Research under Saved reports. Search by title. Archiving removes the report from this list and prevents further downloads. The report, underlying runs, previous receipts and audit history remain stored. There is no automatic deletion or public sharing.

A risk report copies the closing valuation, holdings, benchmark, thresholds, shocks and impacts at save time. The API checks the number of scenarios the user reviewed. Reload after a 409 to inspect changes before saving. Subsequent scenarios do not change earlier reports. Migration 0029 records snapshot links for risk reports and calculation-backed briefs, including existing research reports.

Research reports recheck each quoted passage on every read and export. A superseded or unavailable citation becomes an unavailable marker. The result can therefore differ from a previously downloaded file. Stored calculations retain their input snapshots. Files already downloaded remain under the recipient's control.

## Rendering and export

Choose text, printable HTML, CSV or JSON. Open the downloaded HTML in a browser and use **Print → Save as PDF** for a local PDF. The server does not generate PDF binaries. The HTML contains escaped content and an offline style sheet with no scripts or remote assets. CSV rows contain section, field and value. A leading apostrophe protects formula-like cells, including negative numeric text. Use JSON for exact values and nested data.

Under /api/v1, use the signed-in session and workspace_id for these routes.

- POST /reports saves a conversation brief. POST /risk-runs/{run_id}/reports accepts title and scenario_count. Both require reports.write. Risk sources also require market.read, risk.read and portfolio-analytics.read.
- GET /reports and GET /reports/{report_id} list and open ready reports. The owner must still have active workspace access, documents.read and reports.read. Financial content requires the relevant underlying read permissions.
- POST /reports/{report_id}/exports supports format=txt, html, csv or json. The default is text. Requires reports.export and, for risk reports, portfolio-analytics.export. The attachment has Cache-Control no-store and X-Export-Id. An execution record stores the format, byte count and SHA-256 checksum. No second copy of the rendered content is persisted.
- GET /reports/{report_id}/exports/{export_id} returns the owner's receipt while the report is available. Compare the checksum with the original bytes.
- PATCH /reports/{report_id}/archive requires report read and write access. Archive is a retained state.

## In-app notifications

Under Account, update screen and watchlist matches or paper strategy signals. GET and PUT /api/v1/users/me/notification-preferences use the signed-in account. Submit both screen_match and paper_signal as booleans. Defaults are enabled. The preferences apply across that user's workspaces. Future muted events retain a suppressed delivery record. They cannot appear in the inbox or be acknowledged. Re-enabling does not deliver a backlog. Schedules, signal generation, earlier deliveries and security notices remain independent.

## Privacy review

Request an export under Account. Only a different platform administrator can approve or reject the request in Administration. The owner must confirm the download separately, supplying a fresh step-up code when MFA is active. POST /api/v1/privacy/requests/{request_id}/download accepts a true confirm field. Review and download are audited.

For new profile-v1 requests approval opens a 24-hour access window. The owner can retry during that window. The payload is generated on demand and contains the current profile, time zone, in-app preferences, request ID and expiry. It excludes credentials, tokens, documents, financial history and audit events. It is a limited account export. Older requests without profile-v1 scope cannot authorize this download. Submit a new scoped request instead.

Status progresses from pending review to queued after approval, then ready on first download. Rejection cancels access. Expiry is evaluated on read and download. The 24-hour window controls access only. No account retention period has been selected.

Approval of a deletion request records a decision. It does not purge data, transfer ownership or disable an account. Operators must review holds, shared ownership, backups and retention separately. Preserve audit and run history until a retention policy is approved.
