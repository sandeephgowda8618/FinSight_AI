# Sprint 1 API and permissions

Use the running FastAPI `/openapi.json` for paths, parameters and request schemas. The design pack remains a target catalog. The client uses existing unversioned authentication paths and additive `/api/v1` endpoints. Do not silently replace a legacy path or response shape.

| Area | Operation | Authorization and result |
|---|---|---|
| Browser session | POST /auth/login, GET /auth/me, POST /auth/logout | The browser sends cookies with credentials enabled. A login challenge requires POST /auth/mfa/verify before a session is issued. |
| Session controls | GET /auth/sessions, DELETE /auth/sessions/{session_id} | Only the caller’s active sessions. A successful termination returns 204. |
| Invitations | POST /api/v1/admin/invitations | Platform administrator. Accepts email and display_name. Reissuing to a pending address invalidates its earlier code. No public registration. |
| Recovery | POST /api/v1/auth/recovery-requests, POST /api/v1/auth/password-resets | Public with origin checks. Requests return 202 for known and unknown addresses. A valid code and new_password of 12–1024 characters return 204. Generic rejection on reuse or expiry. |
| Personal profile | GET or PATCH /api/v1/users/me | Session owner. PATCH requires display_name and optionally saves timezone_name for session times (Asia/Kolkata, UTC, America/New_York or Europe/London). Session GET returns the preference. GET additionally accepts a non-expired, unrevoked personal bearer with profile.read. |
| Membership | GET or POST /api/v1/workspaces | Any authenticated user can create a workspace with name and unique slug. Creation assigns the creator as owner and workspace administrator atomically. Lists show active memberships only. |
| Workspace roles | GET or POST /api/v1/workspaces/{workspace_id}/members, DELETE /api/v1/workspaces/{workspace_id}/members/{member_id} | Active workspace administrators manage existing accounts by email and role. POST adds or updates. Only the owner can assign or remove workspace administrators. Owner membership is protected. Operator and standard_user cannot administer members. Platform administration alone grants no membership. |
| Personal credentials | POST or GET /api/v1/api-credentials, DELETE /api/v1/api-credentials/{credential_id} | Session owner. A credential permits only profile.read. The creation response displays its secret once. Storage contains a hash and short prefix. Lifetime is 1–90 days, default 30. DELETE requires explicit confirmation. |
| Privacy | POST /api/v1/privacy/data-exports or /api/v1/privacy/deletion-requests | Session owner. Both require confirmation and return 202 with a persistent request_id. GET /api/v1/privacy/requests or /api/v1/privacy/requests/{request_id} returns the caller’s requests. |
| Review | GET /api/v1/admin/privacy-requests, POST /api/v1/admin/privacy-requests/{request_id}/review | Separate platform administrator. Confirm decision approve or reject. Approval enables a [separate owner download](report-controls.md#privacy-review) for new profile exports. Deletion approval records a decision only. |
| Audit | GET /api/v1/users/me/audit-events or /api/v1/admin/audit-events | Last 50 own actions or 100 recent platform events for administrators. No raw event payloads. |
| Dashboard | GET /api/v1/dashboard/summary | Signed-in user. Personal run counts, observation time and current service states. Market freshness is unknown until a source exists. |
| Models | GET or PATCH /api/v1/settings/models | Platform administrator. GET lists approved origins and current default. Supply origin to discover installed names. PATCH saves a version after discovery. |
| Version history | GET /api/v1/settings/config-versions, POST /api/v1/settings/models/activate, POST /api/v1/settings/config-versions/{version_id}/rollback | Platform administrator. Activation takes a version_id. Both activation paths repeat discovery before replacing the default in a serialized transaction. |
| Diagnostics | POST /api/v1/settings/models/test | Platform administrator, required Idempotency-Key header. Pass an approved origin for discovery or add a matching version_id for a fixed short inference. Returns 202 with job_id and run_id. No model downloads. |
| History | GET /api/v1/jobs, /api/v1/jobs/{job_id}, /api/v1/execution-runs/{run_id}, /api/v1/execution-runs/{run_id}/events | Session owner only. Lists accept limit from 1 to 100 and offset from 0 to 100000. Personal runs never become visible by workspace membership. |
| Probes | GET /api/v1/health/live and /api/v1/health/ready | Public and rate limited. See the release guide. |

Use the configured frontend Origin for browser requests. Add X-Step-Up-Code for an active TOTP factor when changing membership, inviting accounts, managing credentials, submitting or reviewing privacy decisions, or writing model settings. Never put a token or password in a URL. Credentials cannot be used for privileged writes.

## Request examples

Create a workspace with POST /api/v1/workspaces.

```json
{"name":"Research team","slug":"research-team"}
```

Assign an existing user with POST /api/v1/workspaces/{workspace_id}/members.

```json
{"email":"analyst@example.org","role":"standard_user"}
```

Save a draft with PATCH /api/v1/settings/models. Replace the example with an approved origin and a discovered model.

```json
{"origin":"http://127.0.0.1:11434","model":"example-model","parameters":{"temperature":0.2,"top_p":0.9,"max_tokens":256}}
```

Confirmation requests use `{"confirm":true}`. Review additionally requires `"decision":"approve"` or `"decision":"reject"`. Inspect the returned X-Request-ID when troubleshooting. The request header ID is distinct from an account lifecycle request_id.

## Failure handling

A 400 indicates an invalid code, correlation header or insecure production request. A 401 requires authentication. A 403 means authorization, origin or step-up requirements were not met. A 404 may mean the caller cannot access a resource. A 409 indicates conflicting state or idempotency key reuse with different input. A 422 rejects fields or unavailable model choices. Respect Retry-After on a rate-limited probe. A 503 indicates unavailable configuration or a service outage. A validation response omits rejected values. Use a new key only for a genuinely new diagnostic.
