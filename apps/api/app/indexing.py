"""Batched local embeddings with leased work and atomic version publication."""

import json
import os
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.database import connect
from app.platform_api import audit
from app.research import embed, ensure_index, grant, model_profile, vector_ready

BATCH = 4
ACTIVE = """SELECT v.document_version_id FROM research_documents d JOIN document_versions v USING(research_document_id)
WHERE d.workspace_id=%s AND d.owner_user_id=%s AND d.research_document_id=%s
AND d.lifecycle_status='indexed' AND v.is_active"""
JOBS = """SELECT background_job_id AS job_id,status,attempt_count,created_at,started_at,finished_at,
last_error_redacted AS error,payload->>'version' AS version_id,(payload->>'total')::int AS total,
(payload->>'done')::int AS done FROM background_jobs WHERE job_type='document.embed'
AND workspace_id=%s AND requested_by_user_id=%s AND payload->>'document'=%s"""


def enabled():
    if os.getenv("APP_ENV", "development").lower() not in (
        "development",
        "local",
        "test",
    ):
        raise HTTPException(403, "Indexing disabled")


def enqueue_index(w, u, doc, request, retry=None):
    enabled()
    with connect() as conn:
        grant(conn, w, u, "documents.reindex")
        row = conn.execute(ACTIVE + " FOR UPDATE", (w, u, doc)).fetchone()
        if not row:
            raise HTTPException(404, "Document unavailable")
        if not vector_ready(conn) or not os.getenv("OLLAMA_EMBED_MODEL"):
            raise HTTPException(503, "Configure local semantic retrieval first")
        version = row[0]
        if (
            retry
            and not conn.execute(
                JOBS
                + " AND background_job_id=%s AND payload->>'version'=%s AND status IN ('failed','cancelled')",
                (w, u, str(doc), retry, str(version)),
            ).fetchone()
        ):
            raise HTTPException(
                409, "Retry requires a failed or cancelled current version"
            )
        prior = conn.execute(
            JOBS
            + " AND payload->>'version'=%s AND status IN ('queued','running','retry_wait')",
            (w, u, str(doc), str(version)),
        ).fetchone()
        if prior:
            return dict(job_id=prior[0], status=prior[1])
        total = conn.execute(
            "SELECT count(*) FROM document_chunks WHERE document_version_id=%s",
            (version,),
        ).fetchone()[0]
        if not 1 <= total <= 1024:
            raise HTTPException(422, "Invalid excerpt count")
        payload = Jsonb(
            dict(document=str(doc), version=str(version), total=total, done=0)
        )
        eid = conn.execute(
            """INSERT INTO execution_runs(workspace_id,initiated_by_user_id,execution_type,input_parameters)
            VALUES(%s,%s,'document.embed',%s) RETURNING execution_run_id""",
            (w, u, payload),
        ).fetchone()[0]
        jid = conn.execute(
            """INSERT INTO background_jobs(workspace_id,requested_by_user_id,execution_run_id,job_type,payload)
            VALUES(%s,%s,%s,'document.embed',%s) RETURNING background_job_id""",
            (w, u, eid, payload),
        ).fetchone()[0]
        audit(
            conn,
            request,
            u,
            "document.retry" if retry else "document.queue",
            "job",
            jid,
            workspace=w,
        )
        return dict(job_id=jid, status="queued")


def finish(conn, jid, status, error=None):
    eid = conn.execute(
        """UPDATE background_jobs SET status=%s,finished_at=now(),locked_at=NULL,last_error_redacted=%s
        WHERE background_job_id=%s RETURNING execution_run_id""",
        (status, error, jid),
    ).fetchone()[0]
    conn.execute(
        """UPDATE execution_runs SET status=%s,finished_at=now(),error_code=%s WHERE execution_run_id=%s""",
        (status, error, eid),
    )
    conn.execute(
        """UPDATE document_index_jobs SET status=%s,finished_at=now(),last_error_redacted=%s WHERE background_job_id=%s""",
        ("indexed" if status == "completed" else "failed", error, jid),
    )
    conn.execute(
        "DELETE FROM document_embedding_stage WHERE background_job_id=%s", (jid,)
    )


def index_routes(router, current_user):
    @router.get("/{document_id}/index-jobs")
    def history(workspace_id: UUID, document_id: UUID, user=Depends(current_user)):
        u = user["user_id"]
        with connect() as conn:
            grant(conn, workspace_id, u, "documents.reindex")
            return (
                conn.cursor(row_factory=dict_row)
                .execute(
                    JOBS + " ORDER BY created_at DESC LIMIT 10",
                    (workspace_id, u, str(document_id)),
                )
                .fetchall()
            )

    @router.post("/{document_id}/index-jobs/{job_id}/cancel")
    def cancel(
        workspace_id: UUID,
        document_id: UUID,
        job_id: UUID,
        request: Request,
        user=Depends(current_user),
    ):
        u = user["user_id"]
        with connect() as conn:
            grant(conn, workspace_id, u, "documents.reindex")
            job = conn.execute(
                JOBS + " AND background_job_id=%s FOR UPDATE",
                (workspace_id, u, str(document_id), job_id),
            ).fetchone()
            if not job:
                raise HTTPException(404, "Job unavailable")
            if job[1] in ("queued", "running", "retry_wait"):
                finish(conn, job_id, "cancelled", "cancelled")
                audit(
                    conn,
                    request,
                    u,
                    "document.cancel",
                    "job",
                    job_id,
                    workspace=workspace_id,
                )
                return {"status": "cancelled"}
            return {"status": job[1]}

    @router.post("/{document_id}/retry-processing")
    def retry(
        workspace_id: UUID,
        document_id: UUID,
        job_id: UUID,
        request: Request,
        user=Depends(current_user),
    ):
        return enqueue_index(
            workspace_id, user["user_id"], document_id, request, job_id
        )


def claim():
    with connect() as conn:
        row = conn.execute("""SELECT background_job_id,workspace_id,requested_by_user_id,payload,execution_run_id,
            attempt_count,max_attempts,status FROM background_jobs WHERE job_type='document.embed'
            AND ((status IN ('queued','retry_wait') AND available_at<=now()) OR
            (status='running' AND locked_at<now()-interval '3 minutes'))
            ORDER BY available_at,created_at LIMIT 1 FOR UPDATE SKIP LOCKED""").fetchone()
        if not row:
            return None
        jid, w, u, p, eid, count, limit, status = row
        if status == "running" and count + 1 >= limit:
            finish(conn, jid, "failed", "lease_expired")
            return False
        token = conn.execute(
            """UPDATE background_jobs SET status='running',locked_at=clock_timestamp(),
        started_at=coalesce(started_at,now()),attempt_count=%s WHERE background_job_id=%s RETURNING locked_at""",
            (count + int(status == "running"), jid),
        ).fetchone()[0]
        conn.execute(
            "UPDATE execution_runs SET status='running',started_at=coalesce(started_at,now()) WHERE execution_run_id=%s",
            (eid,),
        )
        return jid, w, u, p, token


def lock(conn, jid, token):
    return conn.execute(
        """SELECT attempt_count,max_attempts FROM background_jobs WHERE background_job_id=%s
        AND status='running' AND locked_at=%s FOR UPDATE""",
        (jid, token),
    ).fetchone()


def validate(conn, w, u, p):
    enabled()
    grant(conn, w, u, "documents.reindex")
    if not conn.execute(
        "SELECT 1 FROM users WHERE user_id=%s AND account_status='active' FOR SHARE",
        (u,),
    ).fetchone():
        raise HTTPException(403)
    if not conn.execute(
        ACTIVE + " AND v.document_version_id=%s FOR SHARE",
        (w, u, p["document"], p["version"]),
    ).fetchone():
        raise HTTPException(409)
    if not vector_ready(conn):
        raise HTTPException(503)


def process_index_batch():
    job = claim()
    if not job:
        return job is False
    jid, w, u, p, token = job
    try:
        with connect() as conn:
            validate(conn, w, u, p)
            chunks = conn.execute(
                """SELECT document_chunk_id,text_content FROM document_chunks WHERE document_version_id=%s
                ORDER BY chunk_index LIMIT %s OFFSET %s""",
                (p["version"], BATCH, p["done"]),
            ).fetchall()
        if len(chunks) != min(BATCH, p["total"] - p["done"]):
            raise HTTPException(409)
        provider, key, profile, origin = model_profile()
        if p.get("profile", profile) != profile:
            raise HTTPException(409)
        vectors = embed(provider, key, [c[1] for c in chunks])
        if model_profile()[2] != profile:
            raise HTTPException(409)
        dim = len(vectors[0])
        with connect() as conn:
            if not lock(conn, jid, token):
                return True
            validate(conn, w, u, p)
            idx = ensure_index(conn, w, profile, origin, key, dim)
            p.update(profile=profile, done=p["done"] + len(chunks))
            conn.execute(
                """INSERT INTO document_index_jobs(document_version_id,knowledge_index_id,background_job_id,status,operation_key,
                chunks_expected,chunks_indexed,started_at) VALUES(%s,%s,%s,'processing',%s,%s,%s,now())
                ON CONFLICT(operation_key) DO UPDATE SET chunks_indexed=excluded.chunks_indexed""",
                (p["version"], idx, jid, str(jid), p["total"], p["done"]),
            )
            conn.cursor().executemany(
                "INSERT INTO document_embedding_stage VALUES(%s,%s,%s)",
                [
                    (jid, c[0], json.dumps(v))
                    for c, v in zip(chunks, vectors, strict=True)
                ],
            )
            conn.execute(
                """UPDATE background_jobs SET payload=%s,status='queued',available_at=clock_timestamp(),locked_at=NULL,
                last_error_redacted=NULL WHERE background_job_id=%s""",
                (Jsonb(p), jid),
            )
            if p["done"] == p["total"]:
                count = conn.execute(
                    """INSERT INTO chunk_embeddings(document_chunk_id,knowledge_index_id,embedding,embedding_dimension,embedding_model_key)
                    SELECT s.document_chunk_id,%s,s.vector_text::vector,%s,%s FROM document_embedding_stage s
                    JOIN document_chunks c USING(document_chunk_id) WHERE background_job_id=%s AND c.document_version_id=%s
                    ON CONFLICT(document_chunk_id,knowledge_index_id) DO UPDATE SET embedding=excluded.embedding""",
                    (idx, dim, key, jid, p["version"]),
                ).rowcount
                if count != p["total"]:
                    raise HTTPException(409)
                finish(conn, jid, "completed")
    except Exception as exc:
        code = exc.status_code if isinstance(exc, HTTPException) else 500
        with connect() as conn:
            attempt = lock(conn, jid, token)
            if not attempt:
                return True
            if code == 503 and attempt[0] + 1 < attempt[1]:
                conn.execute(
                    """UPDATE background_jobs SET status='retry_wait',locked_at=NULL,attempt_count=attempt_count+1,
                    available_at=now()+interval '30 seconds',last_error_redacted='provider_unavailable' WHERE background_job_id=%s""",
                    (jid,),
                )
            else:
                finish(
                    conn,
                    jid,
                    "failed",
                    {
                        403: "permission_denied",
                        409: "version_or_profile_changed",
                        503: "provider_unavailable",
                    }.get(code, "index_failed"),
                )
    return True
