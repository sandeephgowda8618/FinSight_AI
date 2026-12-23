"""Authorized exploration, operational evidence and reproducible bar exports."""

import csv
from datetime import UTC, datetime
from io import StringIO
import os
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response
from psycopg.rows import dict_row
from psycopg.sql import SQL
from pydantic import BaseModel, ConfigDict

from app.database import connect
from app.demo_market import FIXTURE, FixtureProvider, fingerprint, reconcile, refresh
from app.platform_api import audit
from app.workspace_access import authorize


class Replay(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: UUID


def export_bars(rows, symbol, period):
    if not rows:
        raise HTTPException(422, "No observations")
    if symbol not in {x[0] for x in FIXTURE}:
        raise HTTPException(422, "Unsupported demo instrument")
    output = StringIO()
    writer = csv.writer(output)
    keys = (
        "open_price",
        "high_price",
        "low_price",
        "close_price",
        "volume",
        "currency_code",
        "data_snapshot_id",
        "data_mode",
        "freshness_status",
        "source_key",
        "source_version",
        "quality_status",
    )
    writer.writerow(
        [
            "symbol",
            "utc",
            "interval",
            "adjustment",
            *keys,
            "period",
            *rows[0]["indicators"],
        ]
    )
    for row in rows:
        writer.writerow(
            [
                symbol,
                row["bar_time"].astimezone(UTC).isoformat(),
                "1d",
                "raw",
                *(row[k] for k in keys),
                period,
                *row["indicators"].values(),
            ]
        )
    return Response(
        output.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{symbol}-{rows[0]["bar_time"].astimezone(UTC).date()}-{rows[-1]["bar_time"].astimezone(UTC).date()}.csv"',
            "Cache-Control": "private, no-store",
        },
    )


SOURCE = """ FROM source_registry r WHERE r.source_key='finsight.demo.v1' AND r.enabled AND r.licence_status='research_only'"""
BATCH = """SELECT ingestion_batch_id AS run_id,data_snapshot_id,status,rows_received,rows_accepted,rows_rejected,
    started_at,finished_at,error_summary,request_metadata->'replay' AS replay
    FROM ingestion_batches WHERE batch_type='demo.daily'"""
SNAP = """SELECT s.data_snapshot_id,s.parent_snapshot_id,s.snapshot_status,s.as_of_at,s.captured_at,s.coverage_start_at,
    s.coverage_end_at,s.source_version,s.record_count,s.quality_summary,s.freshness_status,s.data_mode,r.display_name AS source,
    r.source_key,p.provider_status,p.last_health_check_at
    FROM data_snapshots s JOIN source_registry r USING(source_registry_id)
    LEFT JOIN market_data_providers p ON p.market_data_provider_id=s.market_data_provider_id
    WHERE s.workspace_id IS NULL AND s.dataset_type='daily_bars' AND s.data_mode='demo'
    AND r.source_key='finsight.demo.v1' AND r.enabled AND r.licence_status='research_only'
    AND s.snapshot_status IN ('current','superseded')"""


def explorer_routes(router, current_user, step_up):
    def session(workspace_id: UUID, user=Depends(current_user)):
        with connect() as conn:
            u = user["user_id"]
            authorize(conn, workspace_id, u, "market.read")
            yield conn, workspace_id, u

    def access(ctx, permission):
        conn, w, u = ctx
        authorize(conn, w, u, permission)
        if not conn.execute("SELECT 1" + SOURCE).fetchone():
            raise HTTPException(404, "Source unavailable")
        return conn.cursor(row_factory=dict_row)

    @router.get("/market-data/providers")
    def providers(ctx=Depends(session)):
        cur = access(ctx, "providers.read")
        return cur.execute(
            SQL("""SELECT provider_key,display_name,provider_status,last_health_check_at,data_delay_type,adapter_name
          FROM market_data_providers WHERE provider_key='finsight.demo.v1' AND source_registry_id IN (SELECT source_registry_id""")
            + SQL(SOURCE)
            + SQL(")")
        ).fetchall()

    @router.get("/market-data/source-registry")
    def registry(ctx=Depends(session)):
        return (
            access(ctx, "sources.read")
            .execute(
                "SELECT source_key,source_type,display_name,licence_status" + SOURCE
            )
            .fetchall()
        )

    @router.get("/market-data/ingestion-runs")
    def runs(ctx=Depends(session)):
        return (
            access(ctx, "ingestion.read")
            .execute(BATCH + " ORDER BY started_at DESC LIMIT 25")
            .fetchall()
        )

    @router.get("/market-data/ingestion-runs/{run_id}")
    def details(run_id: UUID, ctx=Depends(session)):
        cur = access(ctx, "ingestion.read")
        row = cur.execute(BATCH + " AND ingestion_batch_id=%s", (run_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Run unavailable")
        row["raw_count"] = cur.execute(
            "SELECT count(*) AS n FROM raw_data_records WHERE ingestion_batch_id=%s",
            (run_id,),
        ).fetchone()["n"]
        return row

    @router.get("/data-quality/issues")
    def issues(ctx=Depends(session)):
        return (
            access(ctx, "quality.read")
            .execute("""SELECT i.ingestion_batch_id AS run_id,i.issue_code,i.issue_detail,i.severity,i.detected_at
            FROM data_quality_issues i JOIN ingestion_batches b USING(ingestion_batch_id)
            WHERE b.batch_type='demo.daily' ORDER BY i.detected_at DESC LIMIT 25""")
            .fetchall()
        )

    @router.post("/market-data/ingestion-runs/{run_id}/reconcile")
    def verify(run_id: UUID, request: Request, ctx=Depends(session)):
        conn, w, u = ctx
        cur = access(ctx, "market-data.reconcile")
        row = cur.execute(
            BATCH + " AND ingestion_batch_id=%s AND status='completed'", (run_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Completed batch unavailable")
        sid = row["data_snapshot_id"]
        bars_verified = bool(sid and reconcile(conn, sid))
        records = conn.execute(
            """SELECT payload,payload_hash,validation_status FROM raw_data_records
            WHERE ingestion_batch_id=%s ORDER BY external_record_key""",
            (run_id,),
        ).fetchall()
        digest = conn.execute(
            "SELECT content_hash FROM data_snapshots WHERE data_snapshot_id=%s", (sid,)
        ).fetchone()
        raw_verified = bool(
            digest
            and len(records) == row["rows_accepted"]
            and all(
                status == "accepted" and fingerprint(payload) == checksum
                for payload, checksum, status in records
            )
            and fingerprint([record[0] for record in records]) == digest[0]
        )
        verified = bars_verified and raw_verified
        audit(
            conn,
            request,
            u,
            "market.reconcile",
            "ingestion_batch",
            run_id,
            workspace=w,
            outcome="success" if verified else "failure",
        )
        return {
            "snapshot_id": sid,
            "verified": verified,
            "raw_verified": raw_verified,
            "bars_verified": bars_verified,
        }

    @router.post("/market-data/ingestion-runs")
    def replay(
        body: Replay, request: Request, workspace_id: UUID, user=Depends(current_user)
    ):
        if "platform.admin" not in user["permissions"] or os.getenv(
            "APP_ENV", ""
        ).lower() not in {"development", "test", "local"}:
            raise HTTPException(403, "Local administrator required")
        step_up(request, user)
        with connect() as conn:
            u = user["user_id"]
            authorize(conn, workspace_id, u, "market-data.ingest")
            authorize(conn, workspace_id, u, "market.read")
            try:
                bid, sid, error = refresh(
                    conn, FixtureProvider(), f"{u}:{body.reference}"
                )
            except RuntimeError:
                raise HTTPException(503, "Fixture disabled") from None
            audit(
                conn,
                request,
                u,
                "market.replay",
                "ingestion_batch",
                bid,
                workspace=workspace_id,
                outcome="failure" if error else "success",
            )
            return dict(
                run_id=bid,
                snapshot_id=sid,
                status="failed" if error else "completed",
                error=error,
            )

    @router.get("/market/overview")
    def overview(
        snapshot_id: UUID | None = None,
        ctx=Depends(session),
        user=Depends(current_user),
    ):
        conn, w, u = ctx

        def allowed(permission):
            try:
                authorize(conn, w, u, permission)
                return True
            except HTTPException as error:
                if error.status_code != 403:
                    raise
                return False

        actions = dict(
            reconcile=allowed("market-data.reconcile"),
            replay="platform.admin" in user["permissions"]
            and os.getenv("APP_ENV", "").lower() in {"local", "development", "test"}
            and allowed("market-data.ingest"),
        )
        cur = conn.cursor(row_factory=dict_row)
        snapshots = cur.execute(
            SNAP
            + " ORDER BY (s.snapshot_status='current') DESC,s.captured_at DESC LIMIT 50"
        ).fetchall()
        current = next(
            (
                s
                for s in snapshots
                if (
                    s["data_snapshot_id"] == snapshot_id
                    if snapshot_id
                    else s["snapshot_status"] == "current"
                )
            ),
            None,
        )
        if not current:
            if snapshot_id:
                raise HTTPException(404, "Snapshot unavailable")
            return {
                "status": "unavailable",
                "snapshots": [],
                "items": [],
                "actions": actions,
            }
        sid = current["data_snapshot_id"]
        items = cur.execute(
            """WITH ordered AS (
          SELECT b.instrument_id,b.bar_time,b.close_price,b.volume,
          lead(b.close_price) OVER(PARTITION BY b.instrument_id ORDER BY b.bar_time DESC) AS previous,
          row_number() OVER(PARTITION BY b.instrument_id ORDER BY b.bar_time DESC) AS pos
          FROM price_bars b WHERE b.data_snapshot_id=%s AND b.quality_status='valid'
          AND b.interval_code='1d' AND b.currency_code='USD' AND b.adjustment_type='raw')
          SELECT i.instrument_id,i.symbol,i.instrument_name,b.bar_time,b.close_price::text AS price,
          b.volume::text,round(100*(b.close_price-b.previous)/b.previous,4)::text AS percent_change
          FROM instruments i JOIN exchanges e USING(exchange_id)
          LEFT JOIN ordered b ON i.instrument_id=b.instrument_id AND b.pos=1
          WHERE e.exchange_code='FSDEMO' AND e.is_active AND i.listing_status='active'
          ORDER BY (b.close_price-b.previous)/b.previous DESC NULLS LAST,i.symbol""",
            (sid,),
        ).fetchall()
        age = (
            (datetime.now(UTC) - current["as_of_at"]).total_seconds()
            if current["as_of_at"]
            else None
        )
        return dict(
            status="demo",
            snapshot=current,
            actions=actions,
            snapshots=snapshots,
            items=items,
            age_days=int(age // 86400) if age is not None else None,
        )
