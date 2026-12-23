"""Private synthetic screening and observation-only signals."""

from decimal import Decimal as D
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.alerts import alert_routes, notify_matches
from app.database import connect
from app.demo_market import DAYS, FIXTURE
from app.performance import load_prices
from app.platform_api import audit
from app.workspace_access import authorize


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Condition(Input):
    metric: Literal["close", "return_pct", "volume", "sma_gap_pct"]
    op: Literal["gte", "lte"]
    value: D = Field(max_digits=18, decimal_places=6)


class Screen(Input):
    name: str = Field(min_length=1, max_length=180)
    logic: Literal["all", "any"]
    conditions: list[Condition] = Field(min_length=1, max_length=6)


class Edit(Screen):
    version: int = Field(ge=1)


class Run(Input):
    screen_id: UUID
    version: int = Field(ge=1)
    reference: UUID


class Strategy(Input):
    strategy_version_id: UUID


def evaluate(prices, volume, screen):
    matches = []
    excluded = []
    for symbol, _, _ in FIXTURE:
        closes = [prices.get(day, {}).get(symbol) for day in DAYS[-5:]]
        p = closes[-1]
        if not p or p < 0:
            excluded.append(symbol)
            continue
        metrics = {
            "close": p,
            "volume": volume.get(symbol),
            "return_pct": 100 * (p / closes[-2] - 1) if closes[-2] else None,
            "sma_gap_pct": 100 * (5 * p / sum(closes) - 1) if all(closes) else None,
        }
        flags = []
        for c in screen.conditions:
            v = metrics[c.metric]
            flags.append(
                None if v is None else (v >= c.value if c.op == "gte" else v <= c.value)
            )
        if None in flags and not (screen.logic == "any" and True in flags):
            excluded.append(symbol)
        elif (all if screen.logic == "all" else any)(flags):
            matches.append(
                dict(
                    symbol=symbol,
                    metrics={
                        k: str(v) if v is not None else None for k, v in metrics.items()
                    },
                    flags=flags,
                )
            )
    matches.sort(key=lambda x: (-D(x["metrics"]["close"]), x["symbol"]))
    return matches, excluded


def signal(
    conn,
    w,
    u,
    iid,
    snapshot,
    rule,
    inputs,
    explanation,
    run=None,
    version=None,
    direction="neutral",
):
    row = conn.execute(
        """INSERT INTO signals(workspace_id,instrument_id,data_snapshot_id,signal_type,screen_run_id,strategy_version_id,
        direction,explanation,triggering_rule,observed_inputs) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT DO NOTHING RETURNING signal_id""",
        (
            w,
            iid,
            snapshot,
            "screen_match" if run else "demo_sma",
            run,
            version,
            direction,
            explanation,
            Jsonb(rule),
            Jsonb(inputs),
        ),
    ).fetchone()
    if not row:
        return conn.execute(
            """SELECT signal_id FROM signals WHERE workspace_id=%s AND strategy_version_id=%s
        AND data_snapshot_id=%s AND instrument_id=%s AND signal_type='demo_sma'""",
            (w, version, snapshot, iid),
        ).fetchone()[0]
    conn.execute(
        """INSERT INTO signal_status_history(signal_id,new_status,changed_by_user_id,reason) VALUES(%s,'new',%s,%s)""",
        (row[0], u, explanation),
    )
    return row[0]


PRIVATE = """ FROM signals g LEFT JOIN screen_runs r USING(screen_run_id)
 LEFT JOIN saved_screens s ON s.saved_screen_id=r.saved_screen_id
 LEFT JOIN strategy_versions v ON v.strategy_version_id=g.strategy_version_id
 LEFT JOIN strategies t ON t.strategy_id=v.strategy_id
 WHERE g.workspace_id=%s AND ((s.workspace_id=g.workspace_id AND s.owner_user_id=%s)
 OR (t.workspace_id=g.workspace_id AND t.owner_user_id=%s))"""


def build_screens(current_user, check_origin):
    from app.strategies import strategy_routes

    router = APIRouter(prefix="/api/v1", dependencies=[Depends(check_origin)])

    def session(workspace_id: UUID, user=Depends(current_user)):
        with connect() as conn:
            u = user["user_id"]
            authorize(conn, workspace_id, u, "market.read")
            yield conn, workspace_id, u

    strategy_routes(router, session)

    @router.get("/screens")
    def screens(ctx=Depends(session)):
        conn, w, u = ctx
        authorize(conn, w, u, "screens.read")
        return (
            conn.cursor(row_factory=dict_row)
            .execute(
                """SELECT saved_screen_id AS screen_id,screen_name AS name,rule_definition AS rules,version_number AS version
        FROM saved_screens WHERE workspace_id=%s AND owner_user_id=%s ORDER BY updated_at DESC""",
                (w, u),
            )
            .fetchall()
        )

    @router.post("/screens", status_code=201)
    def create(body: Screen, request: Request, ctx=Depends(session)):
        conn, w, u = ctx
        authorize(conn, w, u, "screens.write")
        row = conn.execute(
            """INSERT INTO saved_screens(workspace_id,owner_user_id,screen_name,rule_definition)
        VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING saved_screen_id""",
            (w, u, body.name, Jsonb(body.model_dump(mode="json", exclude={"name"}))),
        ).fetchone()
        if not row:
            raise HTTPException(409, "Name already used")
        audit(conn, request, u, "screen.create", "screen", row[0], workspace=w)
        return dict(screen_id=row[0], version=1)

    @router.patch("/screens/{screen_id}")
    def edit(screen_id: UUID, body: Edit, request: Request, ctx=Depends(session)):
        from psycopg.errors import UniqueViolation

        conn, w, u = ctx
        authorize(conn, w, u, "screens.write")
        try:
            row = conn.execute(
                """UPDATE saved_screens SET screen_name=%s,rule_definition=%s,updated_at=now(),version_number=version_number+1
            WHERE workspace_id=%s AND owner_user_id=%s AND saved_screen_id=%s AND version_number=%s RETURNING version_number""",
                (
                    body.name,
                    Jsonb(body.model_dump(mode="json", exclude={"name", "version"})),
                    w,
                    u,
                    screen_id,
                    body.version,
                ),
            ).fetchone()
        except UniqueViolation:
            raise HTTPException(409, "Name already used") from None
        if not row:
            raise HTTPException(409, "Refresh screen before editing")
        audit(conn, request, u, "screen.update", "screen", screen_id, workspace=w)
        return dict(screen_id=screen_id, version=row[0])

    @router.post("/screen-runs", status_code=201)
    def run(body: Run, request: Request, ctx=Depends(session)):
        result = execute_screen(body, ctx)
        conn, w, u = ctx
        audit(
            conn, request, u, "screen.run", "screen_run", result["run_id"], workspace=w
        )
        return result

    @router.get("/screen-runs")
    def history(ctx=Depends(session)):
        conn, w, u = ctx
        authorize(conn, w, u, "screens.read")
        return (
            conn.cursor(row_factory=dict_row)
            .execute(
                """SELECT screen_run_id AS run_id,r.created_at,run_parameters AS parameters,result_count FROM screen_runs r JOIN saved_screens USING(saved_screen_id)
        WHERE workspace_id=%s AND owner_user_id=%s ORDER BY r.created_at DESC LIMIT 50""",
                (w, u),
            )
            .fetchall()
        )

    @router.get("/screen-runs/{run_id}")
    def detail(run_id: UUID, ctx=Depends(session)):
        conn, w, u = ctx
        authorize(conn, w, u, "screens.read")
        cur = conn.cursor(row_factory=dict_row)
        row = cur.execute(
            """SELECT screen_run_id AS run_id,data_snapshot_id,status,run_parameters AS parameters FROM screen_runs JOIN saved_screens USING(saved_screen_id)
        WHERE workspace_id=%s AND owner_user_id=%s AND screen_run_id=%s""",
            (w, u, run_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Run unavailable")
        row["matches"] = cur.execute(
            """SELECT symbol,result_rank,matched_conditions,metrics FROM screen_results JOIN instruments USING(instrument_id) WHERE screen_run_id=%s ORDER BY result_rank""",
            (run_id,),
        ).fetchall()
        return row

    @router.post("/signals/runs")
    def strategy(body: Strategy, request: Request, ctx=Depends(session)):
        conn, w, u = ctx
        for permission in ("signals.run", "backtests.read"):
            authorize(conn, w, u, permission)
        version = body.strategy_version_id
        if conn.execute(
            """SELECT 1 FROM strategy_versions v JOIN strategies s USING(strategy_id)
            WHERE strategy_version_id=%s AND s.workspace_id=%s AND s.owner_user_id=%s AND strategy_definition->>'engine'='paper-v2'""",
            (version, w, u),
        ).fetchone():
            from app.strategies import observe

            result = observe(conn, w, u, version)
            audit(
                conn,
                request,
                u,
                "signal.evaluate",
                "signal",
                UUID(result["signal_id"]),
                workspace=w,
            )
            return result
        row = conn.execute(
            """SELECT data_snapshot_id,strategy_definition,start_date,end_date FROM backtest_runs b JOIN strategy_versions USING(strategy_version_id)
        WHERE b.workspace_id=%s AND b.owner_user_id=%s AND strategy_version_id=%s AND b.status='completed'
        AND execution_assumptions->>'engine' IN ('demo-sma-v1','demo-sma-v2')""",
            (w, u, version),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Strategy unavailable")
        snapshot, rule, start, end = row
        _, prices, _, ids = load_prices(conn, snapshot)
        symbol, n = rule["symbol"], rule["window"]
        days = [d for d in DAYS if start <= d <= end][-n:]
        closes = [prices.get(d, {}).get(symbol) for d in days]
        if len(days) != n or days[-1] != end or not all(closes):
            raise HTTPException(422, "Incomplete series")
        above = closes[-1] * n > sum(closes)
        inputs = dict(
            day=str(end),
            symbol=symbol,
            close=str(closes[-1]),
            average=str(sum(closes) / n),
        )
        reason = f"{symbol} close {'above' if above else 'at or below'} {n}-day average"
        if "settings" in rule:
            from app.backtests import Settings, simulate

            point = simulate(prices, Settings(**rule["settings"]))["points"][-1]
            above = point["target"] == "long"
            inputs.update(point)
            reason = f"{symbol} close · {point['reason']} · {n}-day average"
        sid = signal(
            conn,
            w,
            u,
            ids[symbol],
            snapshot,
            rule,
            inputs,
            reason,
            version=version,
            direction="long" if above else "exit",
        )
        audit(conn, request, u, "signal.evaluate", "signal", sid, workspace=w)
        return dict(signal_id=sid)

    @router.get("/signals")
    def signals(ctx=Depends(session)):
        conn, w, u = ctx
        authorize(conn, w, u, "signals.read")
        return (
            conn.cursor(row_factory=dict_row)
            .execute(
                """SELECT g.signal_id,g.generated_at,g.direction,g.explanation,g.triggering_rule,g.observed_inputs,g.current_status,g.data_snapshot_id,g.strategy_version_id,g.screen_run_id"""
                + PRIVATE
                + " ORDER BY g.generated_at DESC,g.signal_id LIMIT 100",
                (w, u, u),
            )
            .fetchall()
        )

    @router.post("/signals/{signal_id}/acknowledge")
    def acknowledge(signal_id: UUID, request: Request, ctx=Depends(session)):
        conn, w, u = ctx
        for permission in ("signals.read", "signals.run"):
            authorize(conn, w, u, permission)
        row = conn.execute(
            "SELECT g.current_status" + PRIVATE + " AND g.signal_id=%s FOR UPDATE OF g",
            (w, u, u, signal_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Signal unavailable")
        if row[0] == "new":
            conn.execute(
                "UPDATE signals SET current_status='acknowledged' WHERE signal_id=%s",
                (signal_id,),
            )
            conn.execute(
                """INSERT INTO signal_status_history(signal_id,previous_status,new_status,changed_by_user_id)
            VALUES(%s,'new','acknowledged',%s)""",
                (signal_id, u),
            )
            audit(
                conn, request, u, "signal.acknowledge", "signal", signal_id, workspace=w
            )
        return dict(status="acknowledged")

    alert_routes(router, session)
    return router


def execute_screen(body: Run, ctx, *, workflow_id=None, scope=None):
    conn, w, u = ctx
    for permission in ("screens.run", "screens.read", "signals.run"):
        authorize(conn, w, u, permission)
    saved = conn.execute(
        """SELECT screen_name,rule_definition,version_number FROM saved_screens
    WHERE workspace_id=%s AND owner_user_id=%s AND saved_screen_id=%s FOR UPDATE""",
        (w, u, body.screen_id),
    ).fetchone()
    if not saved:
        raise HTTPException(404, "Screen unavailable")
    key = (
        f"workflow:{workflow_id}:{body.reference}"
        if workflow_id
        else f"screen:{u}:{body.reference}"
    )
    payload = body.model_dump(mode="json")
    execution = conn.execute(
        """INSERT INTO execution_runs(workspace_id,initiated_by_user_id,execution_type,idempotency_key,input_parameters,started_at)
    VALUES(%s,%s,'screen',%s,%s,now()) ON CONFLICT DO NOTHING RETURNING execution_run_id""",
        (w, u, key, Jsonb(payload)),
    ).fetchone()
    if not execution:
        prior = conn.execute(
            """SELECT screen_run_id,input_parameters FROM execution_runs JOIN screen_runs USING(execution_run_id)
        WHERE workspace_id=%s AND initiated_by_user_id=%s AND idempotency_key=%s""",
            (w, u, key),
        ).fetchone()
        if prior and prior[1] == payload:
            return dict(run_id=prior[0])
        raise HTTPException(409, "Reference already used")
    if body.version != saved[2]:
        raise HTTPException(409, "Screen has changed")
    screen = Screen(name=saved[0], **saved[1])
    snapshot, times, ids, day, matches, excluded = screen_sample(conn, screen, scope)
    params = dict(
        **(scope or {}),
        **screen.model_dump(mode="json"),
        version=body.version,
        day=str(day),
        excluded=excluded,
    )
    rid = conn.execute(
        """INSERT INTO screen_runs(saved_screen_id,execution_run_id,data_snapshot_id,run_parameters,result_count,status)
    VALUES(%s,%s,%s,%s,%s,%s) RETURNING screen_run_id""",
        (
            body.screen_id,
            execution[0],
            snapshot,
            Jsonb(params),
            len(matches),
            "partial" if excluded else "completed",
        ),
    ).fetchone()[0]
    for rank, m in enumerate(matches, 1):
        symbol = m["symbol"]
        conn.execute(
            """INSERT INTO screen_results(screen_run_id,instrument_id,result_rank,matched_conditions,metrics,observed_at)
        VALUES(%s,%s,%s,%s,%s,%s)""",
            (
                rid,
                ids[symbol],
                rank,
                Jsonb({"flags": m["flags"]}),
                Jsonb(m["metrics"]),
                times[day],
            ),
        )
        signal(
            conn,
            w,
            u,
            ids[symbol],
            snapshot,
            params,
            dict(**m, day=str(day)),
            f"{symbol} matched {screen.name} v{body.version}",
            run=rid,
        )
    conn.execute(
        "UPDATE execution_runs SET status='completed',finished_at=clock_timestamp(),output_summary=%s WHERE execution_run_id=%s",
        (Jsonb({"count": len(matches), "excluded": excluded}), execution[0]),
    )
    notify_matches(conn, w, u, body, rid, snapshot, workflow_id)
    return dict(run_id=rid)


def screen_sample(conn, screen, scope):
    snapshot, prices, times, ids = load_prices(conn)
    day = DAYS[-1]
    if day not in times:
        raise HTTPException(422, "Current demo observation unavailable")
    volume = {
        sym: conn.execute(
            """SELECT volume FROM price_bars WHERE instrument_id=%s AND data_snapshot_id=%s
    AND bar_time=%s AND interval_code='1d' AND quality_status='valid' AND adjustment_type='raw' AND currency_code='USD'""",
            (iid, snapshot, times[day]),
        ).fetchone()
        for sym, iid in ids.items()
    }
    matches, excluded = evaluate(
        prices, {k: v[0] for k, v in volume.items() if v}, screen
    )
    if scope:
        matches = [m for m in matches if m["symbol"] in scope["symbols"]]
        excluded = [sym for sym in excluded if sym in scope["symbols"]]
    return snapshot, times, ids, day, matches, excluded
