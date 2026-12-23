"""Workspace-authorized market directory and personal watchlists."""

from datetime import UTC, date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field

from app.database import connect
from app.indicators import annotate
from app.market_explorer import explorer_routes, export_bars
from app.platform_api import audit
from app.workspace_access import authorize


class Name(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=160)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=160)
    display_order: int | None = Field(default=None, ge=0, le=2147483647)


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instrument_id: UUID


DIRECTORY = """SELECT i.instrument_id,i.symbol,i.instrument_name,i.currency_code,e.exchange_code
 FROM instruments i JOIN exchanges e USING(exchange_id)
 WHERE i.listing_status='active' AND e.is_active AND e.exchange_code='FSDEMO'
 AND EXISTS (SELECT 1 FROM source_registry WHERE source_key='finsight.demo.v1'
 AND enabled AND licence_status='research_only')"""

# Compare only adjacent observations in the same snapshot, currency and adjustment basis.
OBSERVATIONS = """SELECT wi.watchlist_id,i.instrument_id,i.symbol,i.instrument_name,i.currency_code,
 q.bar_time,q.close_price::text AS price,q.volume::text,q.data_snapshot_id,q.display_name AS source,
 q.data_mode,q.freshness_status,q.provider_status,(q.close_price-q.previous)::text AS change,
 round(100*(q.close_price-q.previous)/q.previous,4)::text AS percent_change
 FROM watchlists w JOIN watchlist_items wi USING(watchlist_id)
 JOIN instruments i USING(instrument_id)
 LEFT JOIN LATERAL (
 SELECT b.bar_time,b.close_price,b.volume,s.data_snapshot_id,r.display_name,s.data_mode,s.freshness_status,
 (SELECT provider_status FROM market_data_providers p WHERE p.market_data_provider_id=s.market_data_provider_id) AS provider_status,
 lead(b.close_price) OVER (PARTITION BY s.data_snapshot_id ORDER BY b.bar_time DESC) AS previous
 FROM price_bars b JOIN data_snapshots s USING(data_snapshot_id)
 JOIN source_registry r USING(source_registry_id)
 WHERE b.instrument_id=i.instrument_id AND b.currency_code=i.currency_code
 AND s.workspace_id IS NULL AND s.snapshot_status='current' AND s.data_mode='demo'
 AND s.dataset_type='daily_bars' AND r.enabled AND r.source_key='finsight.demo.v1'
 AND r.licence_status='research_only' AND b.quality_status='valid'
 AND b.interval_code='1d' AND b.adjustment_type='raw'
 ORDER BY b.bar_time DESC,s.captured_at DESC LIMIT 1
 ) q ON true
 WHERE w.workspace_id=%s AND w.owner_user_id=%s
 ORDER BY wi.display_order,wi.added_at,i.symbol"""


def build_market(current_user, check_origin, step_up):
    router = APIRouter(prefix="/api/v1", dependencies=[Depends(check_origin)])

    explorer_routes(router, current_user, step_up)

    @router.get("/instruments")
    def search(
        workspace_id: UUID,
        q: str = Query("", max_length=100),
        user=Depends(current_user),
    ):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            authorize(conn, workspace_id, user["user_id"], "market.read")
            cur.execute(
                DIRECTORY
                + """ AND strpos(lower(i.symbol||' '||i.instrument_name),lower(%s))>0
                ORDER BY i.symbol LIMIT 50""",
                (q.strip(),),
            )
            return cur.fetchall()

    @router.get("/instruments/compare")
    def compare(
        workspace_id: UUID,
        instrument_id: list[UUID] = Query(min_length=2, max_length=8),
        start: date | None = None,
        end: date | None = None,
        user=Depends(current_user),
    ):
        if len(set(instrument_id)) != len(instrument_id) or (
            start and end and start > end
        ):
            raise HTTPException(422, "Choose distinct instruments and valid dates")
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            authorize(conn, workspace_id, user["user_id"], "market.read")
            cur.execute(DIRECTORY + " AND i.instrument_id=ANY(%s)", (instrument_id,))
            names = {r["instrument_id"]: r["symbol"] for r in cur}
            if len(names) != len(instrument_id):
                raise HTTPException(404, "Instrument unavailable")
            cur.execute(
                """SELECT b.instrument_id,b.bar_time,b.close_price,s.data_snapshot_id
                FROM price_bars b JOIN data_snapshots s USING(data_snapshot_id)
                JOIN source_registry r USING(source_registry_id)
                WHERE b.instrument_id=ANY(%s) AND b.interval_code='1d' AND b.currency_code='USD'
                AND b.adjustment_type='raw' AND b.quality_status='valid' AND s.workspace_id IS NULL
                AND s.dataset_type='daily_bars' AND s.snapshot_status='current' AND s.data_mode='demo'
                AND r.source_key='finsight.demo.v1' AND r.enabled AND r.licence_status='research_only'
                AND (b.bar_time AT TIME ZONE 'UTC')::date BETWEEN coalesce(%s::date,'-infinity'::date)
                AND coalesce(%s::date,'infinity'::date) ORDER BY b.bar_time""",
                (instrument_id, start, end),
            )
            data = {k: {} for k in instrument_id}
            for r in cur:
                data[r["instrument_id"]][(r["bar_time"], r["data_snapshot_id"])] = r[
                    "close_price"
                ]
            common = sorted(set.intersection(*(set(d) for d in data.values())))
            if len(common) < 2:
                return {"dates": [], "series": [], "status": "insufficient_common_data"}
            series = []
            for key, values in data.items():
                normalized = [100 * values[d] / values[common[0]] for d in common]
                series.append(
                    {
                        "symbol": names[key],
                        "values": [format(n, ".6f") for n in normalized],
                        "return_pct": format(normalized[-1] - 100, ".6f"),
                    }
                )
            return {
                "dates": [d[0] for d in common],
                "series": series,
                "status": "demo",
                "snapshot_id": common[-1][1],
            }

    @router.get("/instruments/{instrument_id}")
    def profile(workspace_id: UUID, instrument_id: UUID, user=Depends(current_user)):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            authorize(conn, workspace_id, user["user_id"], "market.read")
            cur.execute(DIRECTORY + " AND i.instrument_id=%s", (instrument_id,))
            row = cur.fetchone()
            if not row:
                raise HTTPException(404, "Instrument unavailable")
            return row

    @router.get("/instruments/{instrument_id}/bars")
    def bars(
        workspace_id: UUID,
        instrument_id: UUID,
        request: Request,
        snapshot_id: UUID | None = None,
        format: Literal["json", "csv"] = "json",
        start: date | None = None,
        end: date | None = None,
        period: int = Query(20, ge=2, le=90),
        interval: Literal["1d"] = "1d",
        user=Depends(current_user),
    ):
        if start and end and start > end:
            raise HTTPException(422, "Invalid date range")
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            authorize(conn, workspace_id, user["user_id"], "market.read")
            if format == "csv":
                authorize(conn, workspace_id, user["user_id"], "datasets.export")
                if not snapshot_id:
                    raise HTTPException(422, "Choose a snapshot before export")
            cur.execute(DIRECTORY + " AND i.instrument_id=%s", (instrument_id,))
            instrument = cur.fetchone()
            if not instrument:
                raise HTTPException(404, "Instrument unavailable")
            cur.execute(
                """SELECT b.bar_time,b.open_price::text,b.high_price::text,b.low_price::text,
                b.close_price::text,b.volume::text,b.currency_code,s.data_snapshot_id,
                r.display_name AS source,s.freshness_status,s.data_mode,r.source_key,s.source_version,b.quality_status
                FROM price_bars b JOIN data_snapshots s USING(data_snapshot_id)
                JOIN source_registry r USING(source_registry_id)
                WHERE b.instrument_id=%s AND b.currency_code=%s AND b.interval_code=%s
                AND b.adjustment_type='raw' AND b.quality_status='valid'
                AND s.workspace_id IS NULL AND s.dataset_type='daily_bars'
                AND ((%s::uuid IS NULL AND s.snapshot_status='current') OR (s.data_snapshot_id=%s AND s.snapshot_status IN ('current','superseded'))) AND s.data_mode='demo'
                AND r.enabled AND r.source_key='finsight.demo.v1' AND r.licence_status='research_only'
                AND (b.bar_time AT TIME ZONE 'UTC')::date BETWEEN coalesce(%s::date,'-infinity'::date)
                AND coalesce(%s::date,'infinity'::date) ORDER BY b.bar_time""",
                (
                    instrument_id,
                    instrument["currency_code"],
                    interval,
                    snapshot_id,
                    snapshot_id,
                    None,
                    end,
                ),
            )
            rows = annotate(cur.fetchall(), period)
            filtered = [
                row
                for row in rows
                if not start or row["bar_time"].astimezone(UTC).date() >= start
            ]

            if format == "csv":
                audit(
                    conn,
                    request,
                    user["user_id"],
                    "market.export",
                    "snapshot",
                    snapshot_id,
                    workspace=workspace_id,
                )
                return export_bars(filtered, instrument["symbol"], period)
            return filtered

    @router.get("/watchlists")
    def lists(workspace_id: UUID, user=Depends(current_user)):
        actor = user["user_id"]
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            authorize(conn, workspace_id, actor, "watchlists.read")
            authorize(conn, workspace_id, actor, "market.read")
            cur.execute(
                """SELECT watchlist_id,watchlist_name AS name,display_order FROM watchlists
                WHERE workspace_id=%s AND owner_user_id=%s ORDER BY display_order,created_at,watchlist_id""",
                (workspace_id, actor),
            )
            result = {r["watchlist_id"]: {**r, "items": []} for r in cur.fetchall()}
            cur.execute(OBSERVATIONS, (workspace_id, actor))
            for row in cur:
                parent = result.get(row.pop("watchlist_id"))
                if parent is not None:
                    parent["items"].append(row)
            return list(result.values())

    def ordered(conn, workspace, actor):
        authorize(conn, workspace, actor, "watchlists.write")
        conn.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{workspace}:{actor}",)
        )
        return [
            row[0]
            for row in conn.execute(
                """SELECT watchlist_id FROM watchlists
            WHERE workspace_id=%s AND owner_user_id=%s ORDER BY display_order,created_at,watchlist_id FOR UPDATE""",
                (workspace, actor),
            )
        ]

    def normalize(conn, ids):
        for pos, key in enumerate(ids):
            conn.execute(
                "UPDATE watchlists SET display_order=%s WHERE watchlist_id=%s AND display_order<>%s",
                (pos, key, pos),
            )

    @router.post("/watchlists", status_code=201)
    def create(
        workspace_id: UUID, body: Name, request: Request, user=Depends(current_user)
    ):
        actor = user["user_id"]
        with connect() as conn:
            ids = ordered(conn, workspace_id, actor)
            row = conn.execute(
                """INSERT INTO watchlists(workspace_id,owner_user_id,watchlist_name,display_order)
                VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING watchlist_id""",
                (workspace_id, actor, body.name, len(ids)),
            ).fetchone()
            if not row:
                raise HTTPException(409, "Name in use")
            audit(
                conn,
                request,
                actor,
                "watchlist.create",
                "watchlist",
                row[0],
                workspace=workspace_id,
            )
            return {
                "watchlist_id": row[0],
                "name": body.name,
                "display_order": len(ids),
            }

    def owned(conn, workspace, actor, key):
        ids = ordered(conn, workspace, actor)
        if key not in ids:
            raise HTTPException(404, "Watchlist unavailable")
        return ids

    @router.patch("/watchlists/{watchlist_id}")
    def update(
        workspace_id: UUID,
        watchlist_id: UUID,
        body: Change,
        request: Request,
        user=Depends(current_user),
    ):
        actor = user["user_id"]
        with connect() as conn:
            ids = owned(conn, workspace_id, actor, watchlist_id)
            if body.name is None and body.display_order is None:
                raise HTTPException(422, "No changes")
            if body.name:
                if conn.execute(
                    """SELECT 1 FROM watchlists WHERE workspace_id=%s AND owner_user_id=%s
                    AND watchlist_name=%s AND watchlist_id<>%s""",
                    (workspace_id, actor, body.name, watchlist_id),
                ).fetchone():
                    raise HTTPException(409, "Name in use")
                conn.execute(
                    "UPDATE watchlists SET watchlist_name=%s WHERE watchlist_id=%s",
                    (body.name, watchlist_id),
                )
            if body.display_order is not None:
                ids.remove(watchlist_id)
                ids.insert(body.display_order, watchlist_id)
                normalize(conn, ids)
            conn.execute(
                "UPDATE watchlists SET updated_at=now() WHERE watchlist_id=%s",
                (watchlist_id,),
            )
            audit(
                conn,
                request,
                actor,
                "watchlist.update",
                "watchlist",
                watchlist_id,
                workspace=workspace_id,
            )
            return Response(status_code=204)

    @router.delete("/watchlists/{watchlist_id}")
    def delete(
        workspace_id: UUID,
        watchlist_id: UUID,
        request: Request,
        user=Depends(current_user),
    ):
        actor = user["user_id"]
        with connect() as conn:
            ids = owned(conn, workspace_id, actor, watchlist_id)
            conn.execute(
                "DELETE FROM watchlists WHERE watchlist_id=%s", (watchlist_id,)
            )
            ids.remove(watchlist_id)
            normalize(conn, ids)
            audit(
                conn,
                request,
                actor,
                "watchlist.delete",
                "watchlist",
                watchlist_id,
                workspace=workspace_id,
            )
            return Response(status_code=204)

    @router.post("/watchlists/{watchlist_id}/items")
    def add(
        workspace_id: UUID,
        watchlist_id: UUID,
        body: Item,
        request: Request,
        user=Depends(current_user),
    ):
        actor = user["user_id"]
        with connect() as conn:
            owned(conn, workspace_id, actor, watchlist_id)
            authorize(conn, workspace_id, actor, "market.read")
            if not conn.execute(
                DIRECTORY + " AND i.instrument_id=%s", (body.instrument_id,)
            ).fetchone():
                raise HTTPException(404, "Instrument unavailable")
            if not conn.execute(
                """INSERT INTO watchlist_items(watchlist_id,instrument_id)
                VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING instrument_id""",
                (watchlist_id, body.instrument_id),
            ).fetchone():
                raise HTTPException(409, "Already tracked")
            audit(
                conn,
                request,
                actor,
                "watchlist.add",
                "watchlist",
                watchlist_id,
                workspace=workspace_id,
            )
            return Response(status_code=204)

    @router.delete("/watchlists/{watchlist_id}/items/{instrument_id}")
    def remove(
        workspace_id: UUID,
        watchlist_id: UUID,
        instrument_id: UUID,
        request: Request,
        user=Depends(current_user),
    ):
        actor = user["user_id"]
        with connect() as conn:
            owned(conn, workspace_id, actor, watchlist_id)
            if not conn.execute(
                "DELETE FROM watchlist_items WHERE watchlist_id=%s AND instrument_id=%s RETURNING instrument_id",
                (watchlist_id, instrument_id),
            ).fetchone():
                raise HTTPException(404, "Item unavailable")
            audit(
                conn,
                request,
                actor,
                "watchlist.remove",
                "watchlist",
                watchlist_id,
                workspace=workspace_id,
            )
            return Response(status_code=204)

    return router
