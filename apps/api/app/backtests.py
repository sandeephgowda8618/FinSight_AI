"""Bounded historical research on synthetic weekday closes."""

from datetime import date, timedelta
from decimal import Decimal as D
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from app.database import connect
from app.performance import load_prices
from app.platform_api import audit
from app.workspace_access import authorize


class Validation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folds: int = Field(default=1, ge=1, le=5)
    holdout_start: date
    alternatives: list[Annotated[int, Field(ge=2, le=60)]] = Field(
        min_length=1, max_length=5
    )


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_ids: tuple[UUID, UUID]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: UUID
    strategy_version_id: UUID | None = None
    allocation_pct: int = Field(default=100, ge=1, le=100)
    stop_pct: int = Field(default=0, ge=0, le=100)
    max_days: int = Field(default=0, ge=0, le=90)
    validation: Validation | None = None
    symbol: Literal["DEMOA", "DEMOB"]
    benchmark: Literal["DEMOA", "DEMOB"]
    start: date
    end: date
    capital: D = Field(gt=0, max_digits=14, decimal_places=2)
    window: int = Field(ge=2, le=60)
    fee_bps: int = Field(ge=0, le=500)
    slippage_bps: int = Field(ge=0, le=500)


def simulate(prices, b):
    days = sorted(d for d in prices if b.start <= d <= b.end)
    if (
        len(days) <= b.window
        or len(days) > 90
        or days[0] != b.start
        or days[-1] != b.end
    ):
        raise HTTPException(
            422,
            "Choose up to 90 observations including at least one execution after warm-up",
        )
    cash = peak = b.capital
    units = costs = D(0)
    closes, points, trades = [], [], []
    target = False
    entry_price = D(0)
    entry_index = 0
    reason = "warm-up"
    rate = D(b.fee_bps + b.slippage_bps) / 10000
    for i, day in enumerate(days):
        p = prices[day].get(b.symbol)
        benchmark = prices[day].get(b.benchmark)
        if (
            not p
            or p < 0
            or not benchmark
            or benchmark < 0
            or day.weekday() > 4
            or (
                i
                and day - days[i - 1]
                != timedelta(days=3 if days[i - 1].weekday() == 4 else 1)
            )
        ):
            raise HTTPException(422, "Incomplete synthetic weekday series")
        if target != bool(units):
            qty = (
                (cash * b.allocation_pct / 100) // (p * (1 + rate)) if target else units
            )
            if qty:
                if target:
                    entry_price, entry_index = p, i
                value = qty * p
                cost = value * rate
                cash += (-value if target else value) - cost
                units = qty if target else D(0)
                costs += cost
                trades.append(
                    dict(
                        signal_date=str(days[i - 1]),
                        day=str(day),
                        side="buy" if target else "sell",
                        reason=reason,
                        quantity=int(qty),
                        price=str(p),
                        cost=str(cost),
                    )
                )
        equity = cash + units * p
        peak = max(peak, equity)
        points.append(
            dict(
                day=str(day),
                equity=str(equity),
                cash=str(cash),
                units=int(units),
                close=str(p),
                benchmark=str(b.capital * benchmark / prices[b.start][b.benchmark]),
                drawdown_pct=str(100 * (equity / peak - 1)),
            )
        )
        closes.append(p)
        if len(closes) >= b.window:
            total = sum(closes[-b.window :])
            target = p * b.window > total
            reason = "above SMA" if target else "at or below SMA"
            if units and b.stop_pct and p * 100 <= entry_price * (100 - b.stop_pct):
                target, reason = False, "stop loss"
            elif units and b.max_days and i - entry_index + 1 >= b.max_days:
                target, reason = False, "holding limit"
            points[-1].update(
                average=str(total / b.window),
                target="long" if target else "exit",
                reason=reason,
            )
    return dict(
        points=points,
        trades=trades,
        costs=str(costs),
        open_units=int(units),
        return_pct=str(100 * (equity / b.capital - 1)),
        benchmark_pct=str(100 * (benchmark / prices[b.start][b.benchmark] - 1)),
        drawdown_pct=str(min(D(x["drawdown_pct"]) for x in points)),
    )


def validate_windows(prices, body):
    spec = body.validation
    dates = sorted(day for day in prices if spec.holdout_start <= day <= body.end)
    if (
        not dates
        or dates[0] != spec.holdout_start
        or len(dates) // spec.folds <= max(body.window, *spec.alternatives)
    ):
        raise HTTPException(422, "Each fold needs warm-up and an execution day")
    folds = []
    for i in range(spec.folds):
        start = dates[i * len(dates) // spec.folds]
        end = dates[(i + 1) * len(dates) // spec.folds - 1]
        split = spec.model_copy(update={"holdout_start": start})
        fold = validate_split(
            prices, body.model_copy(update={"end": end, "validation": split})
        )
        folds.append(dict(start=str(start), end=str(end), **fold))
    return {**folds[0], "folds": folds}


def validate_split(prices, body):
    spec = body.validation
    windows = [body.window, *spec.alternatives]
    if len(set(windows)) != len(windows):
        raise HTTPException(422, "Choose distinct windows")
    train = {
        day: row
        for day, row in prices.items()
        if body.start <= day < spec.holdout_start
    }
    test = {
        day: row for day, row in prices.items() if spec.holdout_start <= day <= body.end
    }
    if min(len(train), len(test)) <= max(windows) or spec.holdout_start not in test:
        raise HTTPException(
            422, "Each period needs a full window plus an execution day"
        )
    candidates = []
    for window in windows:
        config = body.model_copy(update={"end": max(train), "window": window})
        result = simulate(train, config)
        candidates.append(
            dict(
                window=window,
                return_pct=result["return_pct"],
                drawdown_pct=result["drawdown_pct"],
                costs=result["costs"],
                fills=len(result["trades"]),
            )
        )
    winner = min(candidates, key=lambda x: (-D(x["return_pct"]), x["window"]))["window"]
    config = body.model_copy(update={"start": spec.holdout_start, "window": winner})
    return dict(
        training_end=str(max(train)),
        candidates=candidates,
        selected_window=winner,
        selection="Highest training net return, then shortest window",
        holdout=simulate(test, config),
    )


def build_backtests(current_user, check_origin):
    router = APIRouter(
        prefix="/api/v1/backtest-runs", dependencies=[Depends(check_origin)]
    )

    def access(conn, w, u):
        authorize(conn, w, u, "market.read")
        authorize(conn, w, u, "backtests.read")

    @router.post("", status_code=201)
    def run(
        workspace_id: UUID, body: Settings, request: Request, user=Depends(current_user)
    ):
        w, u = workspace_id, user["user_id"]
        inputs = body.model_dump(mode="json", exclude_none=True)
        key = f"demo-backtest:{u}:{body.reference}"
        with connect() as conn:
            access(conn, w, u)
            authorize(conn, w, u, "backtests.run")
            eid = conn.execute(
                """INSERT INTO execution_runs(workspace_id,initiated_by_user_id,execution_type,status,idempotency_key,input_parameters,started_at)
            VALUES(%s,%s,'demo_backtest','running',%s,%s,now()) ON CONFLICT(workspace_id,idempotency_key) DO NOTHING RETURNING execution_run_id""",
                (w, u, key, Jsonb(inputs)),
            ).fetchone()
            if not eid:
                prior = conn.execute(
                    """SELECT backtest_run_id,input_parameters FROM backtest_runs JOIN execution_runs USING(execution_run_id)
                WHERE backtest_runs.workspace_id=%s AND owner_user_id=%s AND idempotency_key=%s""",
                    (w, u, key),
                ).fetchone()
                if not prior or Settings.model_validate(prior[1]) != body:
                    raise HTTPException(409, "Reference already used")
                return {"run_id": prior[0]}
            source = None
            if body.strategy_version_id:
                from app.strategies import definition, settings

                saved = definition(conn, w, u, body.strategy_version_id)
                if saved["settings"] != settings(inputs):
                    raise HTTPException(409, "Use saved parameters")
                source = UUID(saved["snapshot_id"])
            snapshot, prices, _, ids = load_prices(conn, source)
            result = simulate(prices, body)
            if body.validation:
                result["validation"] = validate_windows(prices, body)
            version = body.strategy_version_id
            if not version:
                strategy = conn.execute(
                    """INSERT INTO strategies(workspace_id,owner_user_id,strategy_name,strategy_status)
                VALUES(%s,%s,%s,'validated') RETURNING strategy_id""",
                    (w, u, f"Demo SMA {eid[0]}"),
                ).fetchone()[0]
                version = conn.execute(
                    """INSERT INTO strategy_versions(strategy_id,version_number,strategy_definition,entry_rules,exit_rules,position_sizing_rules,validation_status,created_by_user_id)
                VALUES(%s,1,%s,'{"close":"above SMA"}',%s,%s,'valid',%s) RETURNING strategy_version_id""",
                    (
                        strategy,
                        Jsonb(
                            dict(
                                symbol=body.symbol, window=body.window, settings=inputs
                            )
                        ),
                        Jsonb(
                            dict(
                                close="at or below SMA",
                                stop_pct=body.stop_pct,
                                max_days=body.max_days,
                            )
                        ),
                        Jsonb(dict(allocation_pct=body.allocation_pct)),
                        u,
                    ),
                ).fetchone()[0]
                conn.execute(
                    "INSERT INTO strategy_universe_instruments VALUES(%s,%s)",
                    (version, ids[body.symbol]),
                )
            cost = conn.execute(
                """INSERT INTO cost_model_versions(workspace_id,model_name,version_number,assumptions,created_by_user_id)
            VALUES(%s,%s,1,%s,%s) RETURNING cost_model_version_id""",
                (
                    w,
                    str(eid[0]),
                    Jsonb(dict(fee_bps=body.fee_bps, slippage_bps=body.slippage_bps)),
                    u,
                ),
            ).fetchone()[0]
            rid = conn.execute(
                """INSERT INTO backtest_runs(execution_run_id,workspace_id,owner_user_id,strategy_version_id,data_snapshot_id,cost_model_version_id,benchmark_instrument_id,start_date,end_date,initial_capital,currency_code,execution_assumptions,integrity_checks,status,data_limitations)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'USD',%s,'{"weekday_continuity":true,"prior_signal":true}','completed','["Synthetic raw closes only"]') RETURNING backtest_run_id""",
                (
                    eid[0],
                    w,
                    u,
                    version,
                    snapshot,
                    cost,
                    ids[body.benchmark],
                    body.start,
                    body.end,
                    body.capital,
                    Jsonb(
                        dict(
                            engine="demo-sma-v2",
                            fill="next close",
                            size="whole shares including costs",
                            allocation_pct=body.allocation_pct,
                            stop_pct=body.stop_pct,
                            max_days=body.max_days,
                        )
                    ),
                ),
            ).fetchone()[0]
            conn.execute(
                "UPDATE execution_runs SET status='completed',finished_at=clock_timestamp(),output_summary=%s WHERE execution_run_id=%s",
                (Jsonb(result), eid[0]),
            )
            if body.validation:
                conn.execute(
                    "UPDATE backtest_runs SET out_of_sample_config=%s WHERE backtest_run_id=%s",
                    (Jsonb(inputs["validation"]), rid),
                )
                for window in body.validation.alternatives:
                    conn.execute(
                        """INSERT INTO strategy_variants(strategy_version_id,variant_name,parameter_overrides,created_by_user_id)
                    VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                        (version, f"SMA {window}", Jsonb({"window": window}), u),
                    )
            audit(conn, request, u, "backtest.run", "backtest", rid, workspace=w)
            return {"run_id": rid}

    @router.get("")
    def history(workspace_id: UUID, user=Depends(current_user)):
        u = user["user_id"]
        with connect() as conn:
            access(conn, workspace_id, u)
            return [
                dict(run_id=r, settings=s)
                for r, s in conn.execute(
                    """SELECT backtest_run_id,input_parameters FROM backtest_runs b JOIN execution_runs USING(execution_run_id)
                WHERE b.workspace_id=%s AND owner_user_id=%s ORDER BY b.created_at DESC LIMIT 50""",
                    (workspace_id, u),
                )
            ]

    def read(w, u, r):
        with connect() as conn:
            access(conn, w, u)
            row = conn.execute(
                """SELECT input_parameters,output_summary,data_snapshot_id,strategy_version_id,cost_model_version_id,b.status,b.execution_assumptions,b.data_limitations FROM backtest_runs b JOIN execution_runs USING(execution_run_id)
            WHERE b.workspace_id=%s AND owner_user_id=%s AND backtest_run_id=%s""",
                (w, u, r),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Run unavailable")
            return dict(
                run_id=r,
                settings=row[0],
                snapshot_id=row[2],
                strategy_version_id=row[3],
                cost_model_version_id=row[4],
                status=row[5],
                assumptions=row[6],
                limitations=row[7],
                **row[1],
            )

    @router.post("/compare")
    def compare(workspace_id: UUID, body: Comparison, user=Depends(current_user)):
        if body.run_ids[0] == body.run_ids[1]:
            raise HTTPException(422, "Choose two distinct runs")
        a, b = [read(workspace_id, user["user_id"], rid) for rid in body.run_ids]
        if a["snapshot_id"] != b["snapshot_id"] or [p["day"] for p in a["points"]] != [
            p["day"] for p in b["points"]
        ]:
            raise HTTPException(422, "Choose the same snapshot and dates")
        return dict(
            runs=[a, b], difference_pp=str(D(a["return_pct"]) - D(b["return_pct"]))
        )

    @router.post("/{run_id}/exports")
    def export(workspace_id: UUID, run_id: UUID, user=Depends(current_user)):
        result = read(workspace_id, user["user_id"], run_id)
        return JSONResponse(
            jsonable_encoder(result),
            headers={
                "Cache-Control": "private, no-store",
                "Content-Disposition": f'attachment; filename="backtest-{run_id}.json"',
            },
        )

    @router.get("/{run_id}")
    def detail(workspace_id: UUID, run_id: UUID, user=Depends(current_user)):
        return read(workspace_id, user["user_id"], run_id)

    @router.get("/{run_id}/trades")
    def trades(workspace_id: UUID, run_id: UUID, user=Depends(current_user)):
        return read(workspace_id, user["user_id"], run_id)["trades"]

    @router.get("/{run_id}/equity-curve")
    def curve(workspace_id: UUID, run_id: UUID, user=Depends(current_user)):
        return read(workspace_id, user["user_id"], run_id)["points"]

    return router
