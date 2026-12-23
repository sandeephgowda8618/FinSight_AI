# ADR 0006 — Account boundaries, diagnostics and migration ownership

2026-12-20. Local implementation under the Sprint 1 direction recorded in conversation.txt.

- A platform administrator can invite new accounts. Password recovery and pending invitations share a short-lived one-time code delivery mechanism. A private mailbox is available for development and tests. Production requires SMTP over TLS. The CLI remains the bootstrap path.
- Any signed-in account can create a workspace. The owner receives a workspace-scoped management role. A membership never grants platform model configuration or private account access.
- Users submit confirmed privacy requests. Another platform administrator records the review decision. Preserve audit and execution history until the retention owner establishes separate periods. Do not automatically erase or export data.
- The browser and API use a shared read-only financial boundary. The only worker operation is a model diagnostic against an operator-approved origin. The worker uses PostgreSQL leases and commits before calling the adapter. The logical job is unique per actor, operation and key. The provider call itself can repeat on a retry. Only a matching leased attempt may publish a result.
- Migrations are ordered, additive and recorded in finsight_migrations under an advisory lock. This supersedes the bootstrap limitation of ADR 0004. Empty and previously managed databases are supported. Existing untracked installations require operator-led reconciliation, backups and a reviewed upgrade plan.
- Embedding identity, dimensions, chunk size and overlap must match the index before activation. Changing any requires rebuilding and validating the replacement index before switching. Sprint 1 tests that compatibility contract. No embedding index or upload service is activated here.
