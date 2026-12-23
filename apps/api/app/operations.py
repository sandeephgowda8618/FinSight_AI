"""Durable, owner-scoped diagnostics. Run python -m app.operations to drain due work."""

from hashlib import sha256
import argparse
import time
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.database import connect
from app.request_logging import write_event
from app.model_provider import Draft, Ollama, Provider, Unavailable


def enqueue(actor: UUID, key: str, correlation: UUID, payload: dict) -> dict:
    kind = "ollama.diagnostic"
    digest = sha256(f"{actor}:{kind}:{key}".encode()).hexdigest()
    with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            INSERT INTO execution_runs(initiated_by_user_id, execution_type, idempotency_key,
                                       correlation_id, input_parameters)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING execution_run_id
        """,
            (actor, kind, digest, correlation, Jsonb(payload)),
        )
        created = cur.fetchone()
        if created:
            cur.execute(
                """
                INSERT INTO background_jobs(execution_run_id, requested_by_user_id, job_type, idempotency_key)
                VALUES (%s,%s,%s,%s)
            """,
                (created["execution_run_id"], actor, kind, digest),
            )
        cur.execute(
            """
            SELECT r.execution_run_id AS run_id, j.background_job_id AS job_id, r.input_parameters,
                   r.status FROM execution_runs r JOIN background_jobs j USING(execution_run_id)
            WHERE r.initiated_by_user_id=%s AND j.idempotency_key=%s
        """,
            (actor, digest),
        )
        row = cur.fetchone()
        if row.pop("input_parameters") != payload:
            raise HTTPException(
                409, "Idempotency key already used with different settings"
            )
        return row


def _finish(cur, job: dict, success: bool, code: str | None) -> None:
    run = job["execution_run_id"]
    attempt = job["attempt_count"]
    status = "completed" if success else "failed"
    retry = (
        code in {"PROVIDER_UNAVAILABLE", "LEASE_EXPIRED"}
        and attempt < job["max_attempts"]
    )
    cur.execute(
        """UPDATE job_attempts SET status=%s, finished_at=now(), error_code=%s
                   WHERE background_job_id=%s AND attempt_number=%s""",
        (status, code, job["background_job_id"], attempt),
    )
    cur.execute(
        """UPDATE execution_steps SET status=%s, finished_at=now(), error_code=%s
                   WHERE execution_run_id=%s AND step_number=%s RETURNING execution_step_id""",
        (status, code, run, attempt),
    )
    step = cur.fetchone()["execution_step_id"]
    cur.execute(
        """INSERT INTO execution_events(execution_run_id, execution_step_id, event_type, severity)
                   VALUES (%s,%s,%s,%s)""",
        (
            run,
            step,
            code or "completed",
            "info" if success else "warning" if retry else "error",
        ),
    )
    cur.execute(
        """UPDATE background_jobs SET status=%s, locked_at=NULL,
                   available_at=now()+make_interval(secs => %s),
                   finished_at=CASE WHEN %s THEN NULL ELSE now() END, last_error_redacted=%s
                   WHERE background_job_id=%s""",
        (
            "retry_wait" if retry else status,
            2 ** (attempt - 1),
            retry,
            code,
            job["background_job_id"],
        ),
    )
    cur.execute(
        """UPDATE execution_runs SET status=%s, error_code=%s,
                   finished_at=CASE WHEN %s THEN NULL ELSE now() END,
                   duration_ms=GREATEST(0,extract(epoch FROM (now()-started_at))*1000)::bigint
                   WHERE execution_run_id=%s""",
        ("queued" if retry else status, code, retry, run),
    )


def process_one(factory=Ollama) -> bool:
    """Commit the lease before network I/O. Fence late results by attempt number."""
    with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute("""
            SELECT j.*, r.input_parameters, r.correlation_id,
                   u.account_status='active' AND u.deleted_at IS NULL AND EXISTS (
                     SELECT 1 FROM role_permissions rp JOIN permissions p USING(permission_id)
                     WHERE rp.role_id=u.platform_role_id AND p.permission_key='platform.admin'
                   ) AS permitted
            FROM background_jobs j JOIN execution_runs r USING(execution_run_id)
            LEFT JOIN users u ON j.requested_by_user_id=u.user_id
            WHERE j.job_type='ollama.diagnostic' AND (
              (j.status IN ('queued','retry_wait') AND j.available_at<=now())
              OR (j.status='running' AND j.locked_at<now()-interval '60 seconds'))
            ORDER BY j.available_at,j.background_job_id LIMIT 1 FOR UPDATE OF j SKIP LOCKED
        """)
        job = cur.fetchone()
        if not job:
            return False
        if job["status"] == "running":
            _finish(cur, job, False, "LEASE_EXPIRED")
            return True
        job["attempt_count"] += 1
        attempt, run, identifier = (
            job["attempt_count"],
            job["execution_run_id"],
            job["background_job_id"],
        )
        cur.execute(
            """UPDATE background_jobs SET status='running', attempt_count=%s, locked_at=now(),
                       started_at=COALESCE(started_at,now()) WHERE background_job_id=%s""",
            (attempt, identifier),
        )
        cur.execute(
            """INSERT INTO job_attempts(background_job_id,attempt_number,status)
                       VALUES (%s,%s,'running')""",
            (identifier, attempt),
        )
        cur.execute(
            """UPDATE execution_runs SET status='running', started_at=COALESCE(started_at,now())
                       WHERE execution_run_id=%s""",
            (run,),
        )
        cur.execute(
            """INSERT INTO execution_steps(execution_run_id,step_number,step_key,status,started_at)
                       VALUES (%s,%s,'model_test','running',now())""",
            (run, attempt),
        )
    code = None
    if not job["permitted"]:
        code = "ACCESS_REVOKED"
    else:
        payload = job["input_parameters"]
        try:
            provider: Provider = factory(payload["origin"])
            if "draft" in payload:
                provider.infer(Draft.model_validate(payload["draft"]))
            else:
                provider.models()
        except Unavailable:
            code = "PROVIDER_UNAVAILABLE"
    with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT 1 FROM background_jobs WHERE background_job_id=%s
                       AND status='running' AND attempt_count=%s FOR UPDATE""",
            (identifier, attempt),
        )
        if cur.fetchone():
            _finish(cur, job, code is None, code)
            cur.execute(
                """INSERT INTO service_health_checks(service_key,status,details_redacted)
                           VALUES ('ollama',%s,%s)""",
                (
                    "healthy"
                    if code is None
                    else "unavailable"
                    if code == "PROVIDER_UNAVAILABLE"
                    else "unknown",
                    Jsonb({"run_id": str(run)}),
                ),
            )
            write_event(
                {
                    "event": "model.diagnostic",
                    "service": "finsight-worker",
                    "run_id": str(run),
                    "correlation_id": str(job["correlation_id"]),
                    "attempt": attempt,
                    "result": code or "completed",
                    "timestamp": datetime.now(UTC).isoformat(),
                    "level": "WARNING" if code else "INFO",
                }
            )
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--watch", action="store_true", help="Poll for new and retryable jobs"
    )
    args = parser.parse_args()
    from app.strategies import process_due_strategy
    from app.alerts import process_due_screen
    from app.indexing import process_index_batch

    while True:
        strategy_scanned = process_due_strategy()
        scanned = process_due_screen()
        indexed = process_index_batch()
        if not process_one() and not scanned and not strategy_scanned and not indexed:
            if not args.watch:
                break
            time.sleep(1)
