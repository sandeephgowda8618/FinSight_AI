"""Versioned model settings, diagnostics and scoped dashboard APIs."""

from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict

from app.database import connect
from app.health import _ollama_status
from app.model_provider import Draft, Ollama, Unavailable, origins
from app.operations import enqueue


def audit(
    conn,
    request: Request,
    actor: UUID,
    action: str,
    kind: str,
    resource: UUID | None,
    outcome: str = "success",
    workspace: UUID | None = None,
) -> None:
    conn.execute(
        """INSERT INTO audit_events(actor_user_id,action_key,resource_type,resource_id,
                    outcome,correlation_id,workspace_id) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
        (
            actor,
            action,
            kind,
            resource,
            outcome,
            request.state.auth_correlation_id,
            workspace,
        ),
    )


class Version(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version_id: UUID


class Diagnostic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: str
    version_id: UUID | None = None


def _version(cur, identifier: UUID) -> dict:
    cur.execute(
        """SELECT c.ai_config_version_id AS version_id, c.version_number, c.is_active,
                          c.generation_parameters AS parameters, m.model_key AS model, p.base_url AS origin
                   FROM ai_config_versions c JOIN ai_models m USING(ai_model_id)
                   JOIN ai_providers p USING(ai_provider_id)
                   WHERE c.ai_config_version_id=%s AND c.config_name='default'""",
        (identifier,),
    )
    result = cur.fetchone()
    if not result:
        raise HTTPException(404, "Configuration not found")
    return result


def build_router(current_user, check_origin, step_up):
    router = APIRouter(prefix="/api/v1", dependencies=[Depends(check_origin)])

    def admin(request: Request, user=Depends(current_user)):
        if "platform.admin" not in user["permissions"]:
            with connect() as conn:
                audit(
                    conn,
                    request,
                    user["user_id"],
                    "models.access",
                    "ai_config",
                    None,
                    "denied",
                )
            raise HTTPException(403, "Permission denied")
        if request.method in {"POST", "PATCH"}:
            step_up(request, user)
        return user["user_id"]

    def discover(
        origin: str, actor: UUID, request: Request, model: str | None = None
    ) -> list[str]:
        if origin not in origins():
            raise HTTPException(422, "Select an approved origin")
        try:
            names = Ollama(origin).models()
        except Unavailable:
            names = None
        if names is None or (model and model not in names):
            with connect() as conn:
                audit(
                    conn,
                    request,
                    actor,
                    "models.validate",
                    "ai_config",
                    None,
                    "failure",
                )
            raise HTTPException(
                503 if names is None else 422, "Provider or model unavailable"
            )
        return names

    @router.get("/settings/models")
    def models(request: Request, origin: str | None = None, actor=Depends(admin)):
        names = discover(origin, actor, request) if origin else []
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""SELECT ai_config_version_id FROM ai_config_versions
                           WHERE is_active AND config_name='default'""")
            row = cur.fetchone()
            active = _version(cur, row["ai_config_version_id"]) if row else None
        return {"origins": origins(), "models": names, "active": active}

    @router.patch("/settings/models", status_code=201)
    def save(draft: Draft, request: Request, actor=Depends(admin)):
        discover(draft.origin, actor, request, draft.model)
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            key = "ollama-" + sha256(draft.origin.encode()).hexdigest()
            cur.execute(
                """INSERT INTO ai_providers(provider_key,display_name,provider_kind,base_url)
                           VALUES (%s,'Ollama','ollama',%s) ON CONFLICT(provider_key)
                           DO UPDATE SET last_health_check_at=now() RETURNING ai_provider_id""",
                (key, draft.origin),
            )
            provider_id = cur.fetchone()["ai_provider_id"]
            cur.execute(
                """INSERT INTO ai_models(ai_provider_id,model_key,model_name,model_type)
                           VALUES (%s,%s,%s,'chat') ON CONFLICT(ai_provider_id,model_key)
                           DO UPDATE SET is_available=true RETURNING ai_model_id""",
                (provider_id, draft.model, draft.model),
            )
            model_id = cur.fetchone()["ai_model_id"]
            cur.execute(
                """INSERT INTO ai_config_versions(ai_model_id,version_number,config_name,
                           generation_parameters,created_by_user_id)
                           SELECT %s, COALESCE(MAX(version_number),0)+1,'default',%s,%s
                           FROM ai_config_versions WHERE ai_model_id=%s RETURNING ai_config_version_id""",
                (model_id, Jsonb(draft.parameters.model_dump()), actor, model_id),
            )
            identifier = cur.fetchone()["ai_config_version_id"]
            audit(conn, request, actor, "models.draft", "ai_config", identifier)
            return _version(cur, identifier)

    @router.get("/settings/config-versions")
    def versions(actor=Depends(admin), limit: int = Query(20, ge=1, le=100)):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT c.ai_config_version_id AS version_id,c.version_number,c.created_at,
                           c.is_active,m.model_key AS model FROM ai_config_versions c
                           JOIN ai_models m USING(ai_model_id) WHERE c.config_name='default'
                           ORDER BY c.created_at DESC LIMIT %s""",
                (limit,),
            )
            return cur.fetchall()

    @router.post("/settings/models/activate")
    def activate(body: Version, request: Request, actor=Depends(admin)):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            version = _version(cur, body.version_id)
        discover(version["origin"], actor, request, version["model"])
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT pg_advisory_xact_lock(hashtext('finsight.model.default'))"
            )
            cur.execute(
                "UPDATE ai_config_versions SET is_active=false WHERE is_active AND config_name='default'"
            )
            cur.execute(
                "UPDATE ai_config_versions SET is_active=true WHERE ai_config_version_id=%s",
                (body.version_id,),
            )
            audit(conn, request, actor, "models.activate", "ai_config", body.version_id)
            return _version(cur, body.version_id)

    @router.post("/settings/config-versions/{version_id}/rollback")
    def rollback(version_id: UUID, request: Request, actor=Depends(admin)):
        return activate(Version(version_id=version_id), request, actor)

    @router.post("/settings/models/test", status_code=202)
    def diagnostic(
        body: Diagnostic,
        request: Request,
        actor=Depends(admin),
        idempotency_key: str = Header(min_length=1, max_length=160),
    ):
        if body.origin not in origins():
            raise HTTPException(422, "Select an approved origin")
        payload = body.model_dump(mode="json")
        if body.version_id:
            with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
                version = _version(cur, body.version_id)
            if version["origin"] != body.origin:
                raise HTTPException(409, "Version uses another origin")
            payload["draft"] = {
                k: version[k] for k in ("model", "parameters", "origin")
            }
        result = enqueue(
            actor, idempotency_key, request.state.auth_correlation_id, payload
        )
        request.state.run_id = result["run_id"]
        return result

    @router.get("/jobs")
    def jobs(
        user=Depends(current_user),
        limit: int = Query(20, ge=1, le=100),
        offset: int = Query(0, ge=0, le=100000),
    ):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT background_job_id AS job_id, execution_run_id AS run_id, status,
                           job_type, attempt_count, created_at, finished_at FROM background_jobs
                           WHERE requested_by_user_id=%s AND workspace_id IS NULL
                           ORDER BY created_at DESC, background_job_id DESC LIMIT %s OFFSET %s""",
                (user["user_id"], limit, offset),
            )
            return cur.fetchall()

    @router.get("/jobs/{job_id}")
    def job(job_id: UUID, user=Depends(current_user)):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT background_job_id AS job_id, execution_run_id AS run_id, status,
                           attempt_count, max_attempts, available_at, finished_at FROM background_jobs
                           WHERE background_job_id=%s AND requested_by_user_id=%s AND workspace_id IS NULL""",
                (job_id, user["user_id"]),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(404, "Job not found")
            return row

    @router.get("/execution-runs/{run_id}")
    def run(run_id: UUID, user=Depends(current_user)):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT execution_run_id AS run_id, status, correlation_id, error_code,
                           queued_at,started_at,finished_at,duration_ms,
                           input_parameters->>'version_id' AS version_id
                           FROM execution_runs WHERE execution_run_id=%s AND initiated_by_user_id=%s
                           AND workspace_id IS NULL""",
                (run_id, user["user_id"]),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(404, "Run not found")
            cur.execute(
                """SELECT execution_step_id AS step_id, step_number, status, error_code
                           FROM execution_steps WHERE execution_run_id=%s ORDER BY step_number""",
                (run_id,),
            )
            return {**row, "steps": cur.fetchall()}

    @router.get("/execution-runs/{run_id}/events")
    def events(
        run_id: UUID,
        user=Depends(current_user),
        limit: int = Query(50, ge=1, le=100),
        offset: int = Query(0, ge=0, le=100000),
    ):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT 1 FROM execution_runs WHERE execution_run_id=%s
                           AND initiated_by_user_id=%s AND workspace_id IS NULL FOR SHARE""",
                (run_id, user["user_id"]),
            )
            if not cur.fetchone():
                raise HTTPException(404, "Run not found")
            cur.execute(
                """SELECT execution_event_id AS event_id,execution_step_id AS step_id,
                           event_type,severity,occurred_at FROM execution_events WHERE execution_run_id=%s
                           ORDER BY occurred_at, execution_event_id LIMIT %s OFFSET %s""",
                (run_id, limit, offset),
            )
            return cur.fetchall()

    @router.get("/dashboard/summary")
    def dashboard(user=Depends(current_user)):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """SELECT status,count(*) AS count FROM execution_runs
                           WHERE initiated_by_user_id=%s AND workspace_id IS NULL GROUP BY status""",
                (user["user_id"],),
            )
            counts = {row["status"]: row["count"] for row in cur.fetchall()}
        return {
            "observed_at": datetime.now(UTC),
            "runs": counts,
            "can_configure": "platform.admin" in user["permissions"],
            "market": {"freshness": "unknown", "as_of": None},
            "services": {"postgresql": "available", "ollama": _ollama_status()},
        }

    return router
