"""Self-service accounts, workspace membership and reviewed privacy requests."""

import json
import secrets
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.auth import token_digest
from app.database import connect
from app.platform_api import audit


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def session_profile(conn, user):
    row = conn.execute(
        "SELECT timezone_name FROM user_preferences WHERE user_id=%s",
        (user["user_id"],),
    ).fetchone()
    return {**_profile(user), "timezone_name": row[0] if row else "Asia/Kolkata"}


class Profile(StrictBody):
    timezone_name: (
        Literal["Asia/Kolkata", "UTC", "America/New_York", "Europe/London"] | None
    ) = None
    display_name: str = Field(min_length=1, max_length=160)


class Workspace(StrictBody):
    name: str = Field(min_length=1, max_length=160)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,178}[a-z0-9]$")


class Member(StrictBody):
    email: EmailStr
    role: Literal["workspace_admin", "operator", "standard_user"] = "standard_user"


class Credential(StrictBody):
    label: str = Field(min_length=1, max_length=120)
    expires_in_days: int = Field(default=30, ge=1, le=90)
    scope: Literal["profile.read"] = "profile.read"


class Confirm(StrictBody):
    confirm: Literal[True]


class Delivery(StrictBody):
    screen_match: bool = Field(strict=True)
    paper_signal: bool = Field(strict=True)


class Review(Confirm):
    decision: Literal["approve", "reject"]


def _profile(user):
    return {key: user[key] for key in ("user_id", "email", "display_name")}


def build_accounts(current_user, check_origin, step_up):
    router = APIRouter(prefix="/api/v1", dependencies=[Depends(check_origin)])

    def sensitive(request: Request, user=Depends(current_user)):
        step_up(request, user)
        return user["user_id"]

    @router.get("/users/me")
    def profile(request: Request, authorization: str | None = Header(None)):
        if authorization is None:
            user = current_user(request.cookies.get("finsight_session"))
            with connect() as conn:
                return session_profile(conn, user)
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token.startswith("fs_"):
            raise HTTPException(401, "Invalid credential")
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """UPDATE api_credentials c SET last_used_at=now() FROM users u
                WHERE c.user_id=u.user_id AND c.workspace_id IS NULL AND c.token_hash=%s
                AND c.revoked_at IS NULL AND c.expires_at>now() AND 'profile.read'=ANY(c.scopes)
                AND u.account_status='active' AND u.deleted_at IS NULL
                RETURNING u.user_id,u.email,u.display_name""",
                (token_digest(token),),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(401, "Invalid credential")
            return row

    @router.patch("/users/me")
    def update(body: Profile, request: Request, user=Depends(current_user)):
        with connect() as conn:
            conn.execute(
                "UPDATE users SET display_name=%s,updated_at=now() WHERE user_id=%s",
                (body.display_name, user["user_id"]),
            )
            audit(
                conn,
                request,
                user["user_id"],
                "profile.update",
                "user",
                user["user_id"],
            )
            if body.timezone_name:
                conn.execute(
                    """INSERT INTO user_preferences(user_id,timezone_name) VALUES (%s,%s)
                    ON CONFLICT(user_id) DO UPDATE SET timezone_name=excluded.timezone_name,updated_at=now()""",
                    (user["user_id"], body.timezone_name),
                )
            return session_profile(conn, {**user, "display_name": body.display_name})

    @router.post("/workspaces", status_code=201)
    def create_workspace(body: Workspace, request: Request, user=Depends(current_user)):
        actor = user["user_id"]
        with connect() as conn:
            row = conn.execute(
                """INSERT INTO workspaces(name,slug,owner_user_id) VALUES (%s,%s,%s)
                ON CONFLICT(slug) DO NOTHING RETURNING workspace_id""",
                (body.name, body.slug, actor),
            ).fetchone()
            if not row:
                raise HTTPException(409, "Workspace slug unavailable")
            conn.execute(
                """INSERT INTO workspace_members(workspace_id,user_id,role_id,joined_at)
                VALUES (%s,%s,(SELECT role_id FROM roles WHERE role_key='workspace_admin'),now())""",
                (row[0], actor),
            )
            audit(conn, request, actor, "workspace.create", "workspace", row[0])
            return {"workspace_id": row[0]}

    @router.get("/workspaces")
    def workspaces(user=Depends(current_user)):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT w.workspace_id,w.name,w.slug,r.role_key,w.owner_user_id=%s AS is_owner
                FROM workspace_members m JOIN workspaces w USING(workspace_id) JOIN roles r USING(role_id)
                WHERE m.user_id=%s AND m.member_status='active' AND w.workspace_status='active'
                ORDER BY w.name,w.workspace_id""",
                (user["user_id"], user["user_id"]),
            )
            return cur.fetchall()

    def manager(conn, workspace_id, actor):
        return conn.execute(
            """SELECT w.owner_user_id FROM workspaces w
            JOIN workspace_members m USING(workspace_id) JOIN roles r USING(role_id)
            WHERE w.workspace_id=%s AND w.workspace_status='active' AND m.user_id=%s
            AND m.member_status='active' AND r.role_key='workspace_admin' AND r.scope='workspace'
            FOR UPDATE OF w,m""",
            (workspace_id, actor),
        ).fetchone()

    @router.get("/workspaces/{workspace_id}/members")
    def members(workspace_id: UUID, user=Depends(current_user)):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            if not manager(conn, workspace_id, user["user_id"]):
                raise HTTPException(404, "Workspace unavailable")
            cur.execute(
                """SELECT m.user_id,u.display_name,r.role_key FROM workspace_members m
                JOIN users u USING(user_id) JOIN roles r USING(role_id)
                WHERE workspace_id=%s AND member_status='active' ORDER BY u.display_name""",
                (workspace_id,),
            )
            return cur.fetchall()

    @router.post("/workspaces/{workspace_id}/members")
    def assign(
        workspace_id: UUID, body: Member, request: Request, actor=Depends(sensitive)
    ):
        with connect() as conn:
            owner = manager(conn, workspace_id, actor)
            if owner:
                target = conn.execute(
                    """SELECT user_id FROM users WHERE lower(email)=lower(%s)
                    AND account_status='active' AND deleted_at IS NULL""",
                    (str(body.email),),
                ).fetchone()
                if not target:
                    raise HTTPException(404, "Active member account required")
                if target[0] != owner[0] and (
                    owner[0] == actor or body.role != "workspace_admin"
                ):
                    existing = conn.execute(
                        """SELECT role_key FROM workspace_members JOIN roles USING(role_id)
                        WHERE workspace_id=%s AND user_id=%s""",
                        (workspace_id, target[0]),
                    ).fetchone()
                    if owner[0] == actor or existing != ("workspace_admin",):
                        conn.execute(
                            """INSERT INTO workspace_members(workspace_id,user_id,role_id,invited_by_user_id,joined_at)
                            VALUES (%s,%s,(SELECT role_id FROM roles WHERE role_key=%s AND scope='workspace'),%s,now())
                            ON CONFLICT(workspace_id,user_id) DO UPDATE SET role_id=excluded.role_id,
                            member_status='active'""",
                            (workspace_id, target[0], body.role, actor),
                        )
                        audit(
                            conn,
                            request,
                            actor,
                            "member.assign." + body.role,
                            "workspace_member",
                            target[0],
                            workspace=workspace_id,
                        )
                        return {"user_id": target[0], "role": body.role}
            audit(
                conn,
                request,
                actor,
                "member.assign",
                "workspace",
                workspace_id,
                "denied",
            )
        raise HTTPException(403, "Permission denied")

    @router.delete("/workspaces/{workspace_id}/members/{member_id}", status_code=204)
    def remove(
        workspace_id: UUID, member_id: UUID, request: Request, actor=Depends(sensitive)
    ):
        with connect() as conn:
            owner = manager(conn, workspace_id, actor)
            if (
                owner
                and member_id != owner[0]
                and conn.execute(
                    """UPDATE workspace_members m
                SET member_status='removed' FROM roles r WHERE m.role_id=r.role_id
                AND m.workspace_id=%s AND m.user_id=%s AND m.member_status='active'
                AND (r.role_key<>'workspace_admin' OR %s) RETURNING m.user_id""",
                    (workspace_id, member_id, actor == owner[0]),
                ).fetchone()
            ):
                audit(
                    conn,
                    request,
                    actor,
                    "member.remove",
                    "workspace_member",
                    member_id,
                    workspace=workspace_id,
                )
                return
            audit(
                conn,
                request,
                actor,
                "member.remove",
                "workspace",
                workspace_id,
                "denied",
            )
        raise HTTPException(403, "Permission denied")

    @router.get("/api-credentials")
    def credentials(user=Depends(current_user)):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT api_credential_id AS credential_id,label,token_prefix,scopes,
                expires_at,revoked_at,last_used_at,created_at FROM api_credentials
                WHERE user_id=%s AND workspace_id IS NULL ORDER BY created_at DESC""",
                (user["user_id"],),
            )
            return cur.fetchall()

    @router.post("/api-credentials", status_code=201)
    def issue(
        body: Credential, request: Request, response: Response, actor=Depends(sensitive)
    ):
        secret = "fs_" + secrets.token_urlsafe(32)
        with connect() as conn:
            identifier, expires = conn.execute(
                """INSERT INTO api_credentials
                (user_id,label,token_prefix,token_hash,scopes,expires_at)
                VALUES (%s,%s,%s,%s,ARRAY['profile.read'],now()+make_interval(days=>%s))
                RETURNING api_credential_id,expires_at""",
                (
                    actor,
                    body.label,
                    secret[:10],
                    token_digest(secret),
                    body.expires_in_days,
                ),
            ).fetchone()
            audit(
                conn, request, actor, "credential.create", "api_credential", identifier
            )
        response.headers["Cache-Control"] = "no-store"
        return {
            "credential_id": identifier,
            "token": secret,
            "expires_at": expires,
            "scope": body.scope,
        }

    @router.delete("/api-credentials/{credential_id}", status_code=204)
    def revoke(
        credential_id: UUID, body: Confirm, request: Request, actor=Depends(sensitive)
    ):
        with connect() as conn:
            row = conn.execute(
                """UPDATE api_credentials SET revoked_at=now()
                WHERE api_credential_id=%s AND user_id=%s AND revoked_at IS NULL AND workspace_id IS NULL
                RETURNING api_credential_id""",
                (credential_id, actor),
            ).fetchone()
            audit(
                conn,
                request,
                actor,
                "credential.revoke",
                "api_credential",
                credential_id,
                "success" if row else "denied",
            )
        if not row:
            raise HTTPException(404, "Credential unavailable")

    def preferences(conn, actor):
        values = dict(
            conn.execute(
                """SELECT notification_type,enabled FROM notification_preferences
            WHERE user_id=%s AND channel='in_app' AND notification_type IN ('screen_match','paper_signal')""",
                (actor,),
            ).fetchall()
        )
        return {
            "screen_match": values.get("screen_match", True),
            "paper_signal": values.get("paper_signal", True),
        }

    @router.get("/users/me/notification-preferences")
    def read_preferences(user=Depends(current_user)):
        with connect() as conn:
            return preferences(conn, user["user_id"])

    @router.put("/users/me/notification-preferences")
    def save_preferences(body: Delivery, request: Request, user=Depends(current_user)):
        actor = user["user_id"]
        with connect() as conn:
            conn.cursor().executemany(
                """INSERT INTO notification_preferences(user_id,notification_type,channel,enabled)
                VALUES(%s,%s,'in_app',%s) ON CONFLICT(user_id,notification_type,channel) DO UPDATE SET enabled=excluded.enabled""",
                [(actor, key, value) for key, value in body.model_dump().items()],
            )
            audit(conn, request, actor, "notifications.preferences", "user", actor)
            return preferences(conn, actor)

    @router.post("/privacy/requests/{request_id}/download")
    def download_account(
        request_id: UUID, body: Confirm, request: Request, user=Depends(current_user)
    ):
        actor = sensitive(request, user)
        with connect() as conn:
            row = conn.execute(
                """UPDATE data_export_requests SET request_status='ready',completed_at=coalesce(completed_at,now())
                WHERE data_export_request_id=%s AND user_id=%s AND requested_by_user_id=%s
                AND export_scope->>'review'='approve' AND export_scope->>'package'='profile-v1'
                AND request_status IN ('queued','ready') AND artifact_expires_at>now()
                RETURNING artifact_expires_at""",
                (request_id, actor, actor),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Approved export unavailable")
            data = dict(
                request_id=str(request_id),
                scope="profile-v1",
                expires_at=row[0].isoformat(),
                profile=session_profile(conn, user),
                notifications=preferences(conn, actor),
            )
            audit(
                conn, request, actor, "privacy.download", "privacy_request", request_id
            )
            return Response(
                json.dumps(data, default=str, ensure_ascii=False, indent=2),
                media_type="application/json",
                headers={
                    "Content-Disposition": "attachment; filename=account-profile.json",
                    "Cache-Control": "no-store",
                },
            )

    @router.post("/privacy/data-exports", status_code=202)
    def export(body: Confirm, request: Request, actor=Depends(sensitive)):
        with connect() as conn:
            identifier = conn.execute(
                """INSERT INTO data_export_requests(user_id,requested_by_user_id,export_scope)
                VALUES (%s,%s,'{"personal":true,"review":"pending","package":"profile-v1"}') RETURNING data_export_request_id""",
                (actor, actor),
            ).fetchone()[0]
            audit(conn, request, actor, "privacy.export", "export", identifier)
        return {"request_id": identifier, "status": "pending_review"}

    @router.post("/privacy/deletion-requests", status_code=202)
    def deletion(body: Confirm, request: Request, actor=Depends(sensitive)):
        with connect() as conn:
            identifier = conn.execute(
                """INSERT INTO account_deletion_requests
                (target_user_id,requested_by_user_id,request_status,retention_and_ownership_plan)
                VALUES (%s,%s,'under_review','{"preserve_audit":true,"preserve_runs":true,
                "review_shared_ownership":true,"review_backups":true,"check_legal_hold":true}')
                RETURNING account_deletion_request_id""",
                (actor, actor),
            ).fetchone()[0]
            audit(conn, request, actor, "privacy.deletion", "deletion", identifier)
        return {"request_id": identifier, "status": "under_review"}

    @router.get("/privacy/requests/{request_id}")
    def privacy_status(request_id: UUID, user=Depends(current_user)):
        actor = user["user_id"]
        with connect() as conn:
            row = conn.execute(
                """SELECT request_status FROM account_deletion_requests
                WHERE account_deletion_request_id=%s AND target_user_id=%s UNION ALL
                SELECT CASE WHEN artifact_expires_at<=now() THEN 'expired' WHEN export_scope->>'review'='pending' THEN 'pending_review'
                            ELSE request_status END FROM data_export_requests
                WHERE data_export_request_id=%s AND user_id=%s""",
                (request_id, actor, request_id, actor),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Request unavailable")
            return {"request_id": request_id, "status": row[0]}

    @router.get("/privacy/requests")
    def requests(user=Depends(current_user)):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT account_deletion_request_id AS request_id,'deletion' AS kind,
                requested_at,request_status AS status,NULL::timestamptz AS expires_at FROM account_deletion_requests WHERE target_user_id=%s
                UNION ALL SELECT data_export_request_id,'export',requested_at,
                CASE WHEN artifact_expires_at<=now() THEN 'expired' WHEN export_scope->>'review'='pending' THEN 'pending_review' ELSE request_status END,artifact_expires_at
                FROM data_export_requests WHERE user_id=%s ORDER BY requested_at DESC""",
                (user["user_id"], user["user_id"]),
            )
            return cur.fetchall()

    @router.get("/admin/privacy-requests")
    def queue(user=Depends(current_user)):
        if "platform.admin" not in user["permissions"]:
            raise HTTPException(403, "Permission denied")
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT account_deletion_request_id AS request_id,'deletion' AS kind,
                requested_at,target_user_id AS user_id FROM account_deletion_requests
                WHERE request_status='under_review' AND target_user_id<>%s UNION ALL
                SELECT data_export_request_id,'export',requested_at,user_id FROM data_export_requests
                WHERE export_scope->>'review'='pending' AND user_id<>%s ORDER BY requested_at""",
                (user["user_id"], user["user_id"]),
            )
            return cur.fetchall()

    @router.post("/admin/privacy-requests/{request_id}/review")
    def review(
        request_id: UUID, body: Review, request: Request, user=Depends(current_user)
    ):
        if "platform.admin" not in user["permissions"]:
            raise HTTPException(403, "Permission denied")
        actor = sensitive(request, user)
        approved = body.decision == "approve"
        with connect() as conn:
            row = conn.execute(
                """UPDATE account_deletion_requests SET request_status=%s,
                approved_by_user_id=CASE WHEN %s THEN %s ELSE NULL END,
                approved_at=CASE WHEN %s THEN now() ELSE NULL END
                WHERE account_deletion_request_id=%s AND target_user_id<>%s AND request_status='under_review'
                RETURNING request_status""",
                (
                    "approved" if approved else "rejected",
                    approved,
                    actor,
                    approved,
                    request_id,
                    actor,
                ),
            ).fetchone()
            if not row:
                row = conn.execute(
                    """UPDATE data_export_requests SET request_status=%s,
                    artifact_expires_at=CASE WHEN %s AND export_scope->>'package'='profile-v1' THEN now()+interval '24 hours' END,
                    export_scope=jsonb_set(export_scope,'{review}',to_jsonb(%s::text))
                    WHERE data_export_request_id=%s AND user_id<>%s AND export_scope->>'review'='pending'
                    RETURNING request_status""",
                    (
                        "queued" if approved else "cancelled",
                        approved,
                        body.decision,
                        request_id,
                        actor,
                    ),
                ).fetchone()
            if not row:
                raise HTTPException(404, "Request unavailable")
            audit(
                conn,
                request,
                actor,
                "privacy." + body.decision,
                "privacy_request",
                request_id,
            )
            return {"status": row[0]}

    @router.get("/admin/audit-events")
    def admin_events(user=Depends(current_user)):
        if "platform.admin" not in user["permissions"]:
            raise HTTPException(403, "Permission denied")
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""SELECT audit_event_id,actor_user_id,workspace_id,action_key,
                           resource_type,resource_id,outcome,correlation_id,occurred_at
                           FROM audit_events ORDER BY occurred_at DESC, audit_event_id DESC LIMIT 100""")
            return cur.fetchall()

    @router.get("/users/me/audit-events")
    def own_events(user=Depends(current_user)):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT action_key,outcome,occurred_at FROM audit_events
                WHERE actor_user_id=%s ORDER BY occurred_at DESC LIMIT 50""",
                (user["user_id"],),
            )
            return cur.fetchall()

    return router
