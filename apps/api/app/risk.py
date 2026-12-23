"""Owner-scoped historical close analysis and fixed-quantity custom shocks."""

import csv
from datetime import date
from decimal import Decimal as D
from io import StringIO
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from app.database import connect
from app.performance import calculate, verified_history
from app.platform_api import audit
from app.workspace_access import authorize


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: UUID
    demoa: D = Field(ge=-100, le=100, decimal_places=2)
    demob: D = Field(ge=-100, le=100, decimal_places=2)
    loss_limit: D = Field(ge=0, le=100, decimal_places=2)
    weight_limit: D = Field(ge=0, le=100, decimal_places=2)


class Run(BaseModel):
    model_config = ConfigDict(extra="forbid")
    portfolio_id: UUID
    revision: int = Field(gt=0)
    end: date
    benchmark: Literal["DEMOA", "DEMOB"]
    scenario: Scenario


def stress(base, scenario):
    changes = []
    pnl = D(0)
    equity = D(base["equity"])
    for p in base["positions"]:
        shock = {"DEMOA": scenario.demoa, "DEMOB": scenario.demob}[p["symbol"]]
        impact = D(p["value"]) * shock / 100
        pnl += impact
        changes.append(
            dict(
                **p,
                shock_pct=str(shock),
                impact=str(impact),
                overweight=D(p["value"]) * 100 > equity * scenario.weight_limit,
            )
        )
    return dict(
        inputs=scenario.model_dump(mode="json"),
        positions=changes,
        pnl=str(pnl),
        pnl_pct=str(pnl * 100 / equity),
        stressed=str(equity + pnl),
        exceeds_loss=-pnl * 100 > scenario.loss_limit * equity,
    )


def baseline(events, prices, sid, body):
    end = body.end
    if end not in prices or end < events[0]["day"]:
        raise HTTPException(422, "Choose an available close")
    history = [e for e in events if e["day"] <= end]
    result = calculate(
        {d: p for d, p in prices.items() if d <= end}, history, body.benchmark
    )
    last = result["points"][-1]
    equity = D(last["equity"])
    positions = []
    for symbol, units in sorted(result["holdings"].items()):
        quote = prices[end][symbol]
        value = D(units) * quote
        positions.append(
            dict(
                symbol=symbol,
                units=units,
                close=str(quote),
                value=str(value),
                weight_pct=str(value * 100 / equity),
            )
        )
    cash = sum(
        e["amount"] if e["kind"] in ("deposit", "sell", "dividend") else -e["amount"]
        for e in history
    )
    if (
        cash != D(last["cash"])
        or cash + sum(D(p["value"]) for p in positions) != equity
    ):
        raise HTTPException(409, "Ledger mismatch")
    return dict(
        snapshot_id=str(sid),
        model="close-stress-v1",
        revision=len(events),
        end=end.isoformat(),
        cash=str(cash),
        equity=str(equity),
        positions=positions,
        portfolio_pct=last["total_pct"],
        benchmark=body.benchmark,
        benchmark_pct=last["benchmark_pct"],
        series=[{**p, "day": p["day"].isoformat()} for p in result["points"]],
    )


def save_test(conn, w, u, rid, base, scenario):
    detail = stress(base, scenario)
    definition = Jsonb(detail["inputs"])
    key = conn.execute(
        """INSERT INTO stress_scenarios(workspace_id,owner_user_id,scenario_name,scenario_type,shocks)
        VALUES(%s,%s,%s,'custom',%s) ON CONFLICT DO NOTHING RETURNING stress_scenario_id""",
        (w, u, f"Custom {rid} {scenario.reference}", definition),
    ).fetchone()
    if not key:
        prior = conn.execute(
            """SELECT result_detail FROM risk_stress_results WHERE risk_run_id=%s
            AND scenario_definition_snapshot=%s""",
            (rid, definition),
        ).fetchone()
        if not prior:
            raise HTTPException(409, "Scenario reference reused")
        return prior[0]
    conn.execute(
        """INSERT INTO risk_stress_results(risk_run_id,stress_scenario_id,pnl_amount,pnl_percent,
        stressed_portfolio_value,result_detail,scenario_definition_snapshot,limitation)
        VALUES(%s,%s,%s,%s,%s,%s,%s,'Synthetic USD closing prices with unchanged cash')""",
        (
            rid,
            key[0],
            detail["pnl"],
            detail["pnl_pct"],
            detail["stressed"],
            Jsonb(detail),
            definition,
        ),
    )
    return detail


def csv_file(run_id, base, tests):
    out = StringIO()
    writer = csv.writer(out)
    writer.writerow(
        [
            "run",
            "snapshot",
            "model",
            "revision",
            "date_utc",
            "benchmark",
            "benchmark_pct",
            "portfolio_pct",
            "cash_usd",
            "equity_usd",
            "reference",
            "demoa_pct",
            "demob_pct",
            "loss_limit_pct",
            "weight_limit_pct",
            "pnl_usd",
            "pnl_pct",
            "stressed_usd",
            "loss_breach",
            "symbol",
            "units",
            "close",
            "value",
            "weight_pct",
            "impact_usd",
            "overweight",
        ]
    )
    for test in tests:
        args = test["inputs"]
        for p in test["positions"] or [{}]:
            writer.writerow(
                [
                    run_id,
                    base["snapshot_id"],
                    base["model"],
                    base["revision"],
                    base["end"],
                    base["benchmark"],
                    base["benchmark_pct"],
                    base["portfolio_pct"],
                    base["cash"],
                    base["equity"],
                    args["reference"],
                    args["demoa"],
                    args["demob"],
                    args["loss_limit"],
                    args["weight_limit"],
                    test["pnl"],
                    test["pnl_pct"],
                    test["stressed"],
                    test["exceeds_loss"],
                    *[
                        p.get(k)
                        for k in (
                            "symbol",
                            "units",
                            "close",
                            "value",
                            "weight_pct",
                            "impact",
                            "overweight",
                        )
                    ],
                ]
            )
    return Response(
        out.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="stress-{run_id}.csv"',
            "Cache-Control": "no-store",
        },
    )


def build_risk(current_user, check_origin):
    router = APIRouter(prefix="/api/v1/risk-runs", dependencies=[Depends(check_origin)])

    def access(workspace_id: UUID, user=Depends(current_user)):
        with connect() as conn:
            actor = user["user_id"]
            for permission in ("market.read", "portfolio-analytics.read", "risk.read"):
                authorize(conn, workspace_id, actor, permission)
            yield conn, workspace_id, actor

    def saved(run_id: UUID, ctx=Depends(access)):
        conn, w, u = ctx
        row = conn.execute(
            """SELECT output_summary FROM risk_runs r JOIN execution_runs USING(execution_run_id)
            WHERE risk_run_id=%s AND r.workspace_id=%s AND r.owner_user_id=%s""",
            (run_id, w, u),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Run unavailable")
        return row[0]

    @router.post("")
    def create(body: Run, request: Request, ctx=Depends(access)):
        conn, w, u = ctx
        authorize(conn, w, u, "risk.run")
        pid = body.portfolio_id
        events, (sid, prices, _, ids) = verified_history(conn, w, u, pid)
        args = body.model_dump(mode="json")
        token = f"risk:{u}:{body.scenario.reference}"
        execution = conn.execute(
            """INSERT INTO execution_runs(workspace_id,initiated_by_user_id,execution_type,status,idempotency_key,input_parameters,started_at)
            VALUES(%s,%s,'portfolio_risk','running',%s,%s,clock_timestamp()) ON CONFLICT DO NOTHING RETURNING execution_run_id""",
            (w, u, token, Jsonb(args)),
        ).fetchone()
        if not execution:
            previous = conn.execute(
                """SELECT risk_run_id,input_parameters FROM execution_runs e JOIN risk_runs r USING(execution_run_id)
                WHERE e.workspace_id=%s AND e.idempotency_key=%s AND r.owner_user_id=%s""",
                (w, token, u),
            ).fetchone()
            if not previous or previous[1] != args:
                raise HTTPException(409, "Run reference reused")
            return {"run_id": previous[0]}
        if body.revision != len(events):
            raise HTTPException(409, "Refresh history")
        base = baseline(events, prices, sid, body)
        rid = conn.execute(
            """INSERT INTO risk_runs(execution_run_id,workspace_id,owner_user_id,portfolio_id,risk_model_version_id,data_snapshot_id,
            benchmark_instrument_id,calculation_method,start_date,end_date,config_snapshot,status,data_limitations)
            VALUES(%s,%s,%s,%s,(SELECT risk_model_version_id FROM risk_model_versions WHERE model_key='demo_close_stress' AND version_number=1),
            %s,%s,'historical',%s,%s,%s,'completed','["Synthetic USD daily closes only"]') RETURNING risk_run_id""",
            (
                execution[0],
                w,
                u,
                pid,
                sid,
                ids[body.benchmark],
                events[0]["day"],
                body.end,
                Jsonb(args),
            ),
        ).fetchone()[0]
        for p in base["positions"]:
            conn.execute(
                """INSERT INTO risk_run_positions(risk_run_id,instrument_id,quantity,market_value,portfolio_weight,currency_code)
                VALUES(%s,%s,%s,%s,%s,'USD')""",
                (
                    rid,
                    ids[p["symbol"]],
                    p["units"],
                    p["value"],
                    D(p["weight_pct"]) / 100,
                ),
            )
        save_test(conn, w, u, rid, base, body.scenario)
        conn.execute(
            """UPDATE execution_runs SET status='completed',output_summary=%s,finished_at=clock_timestamp() WHERE execution_run_id=%s""",
            (Jsonb(base), execution[0]),
        )
        audit(conn, request, u, "risk.run", "risk_run", rid, workspace=w)
        return {"run_id": rid}

    @router.get("")
    def recent(portfolio_id: UUID, ctx=Depends(access)):
        conn, w, u = ctx
        return [
            dict(run_id=r, end=d, created_at=t)
            for r, d, t in conn.execute(
                """SELECT risk_run_id,end_date,created_at FROM risk_runs
            WHERE workspace_id=%s AND owner_user_id=%s AND portfolio_id=%s ORDER BY created_at DESC LIMIT 50""",
                (w, u, portfolio_id),
            )
        ]

    @router.get("/{run_id}")
    def read(base=Depends(saved)):
        return {k: v for k, v in base.items() if k != "series"}

    @router.get("/{run_id}/time-series")
    def series(base=Depends(saved)):
        return base["series"]

    @router.post("/{run_id}/stress-tests")
    def additional(
        run_id: UUID,
        body: Scenario,
        request: Request,
        ctx=Depends(access),
        base=Depends(saved),
    ):
        conn, w, u = ctx
        authorize(conn, w, u, "risk.run")
        result = save_test(conn, w, u, run_id, base, body)
        audit(conn, request, u, "risk.stress", "risk_run", run_id, workspace=w)
        return result

    @router.get("/{run_id}/stress-tests")
    def tests(
        run_id: UUID,
        request: Request,
        format: Literal["json", "csv"] = "json",
        ctx=Depends(access),
        base=Depends(saved),
    ):
        conn, w, u = ctx
        rows = [
            r[0]
            for r in conn.execute(
                """SELECT result_detail FROM risk_stress_results JOIN stress_scenarios USING(stress_scenario_id)
            WHERE risk_run_id=%s ORDER BY created_at,stress_scenario_id""",
                (run_id,),
            )
        ]
        if format == "csv":
            authorize(conn, w, u, "portfolio-analytics.export")
            audit(conn, request, u, "risk.export", "risk_run", run_id, workspace=w)
            return csv_file(run_id, base, rows)
        return rows

    return router
