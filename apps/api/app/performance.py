"""Daily close accounting for the synthetic USD series only."""

from collections import defaultdict
from datetime import UTC, date
from decimal import Decimal as D
from statistics import mean, stdev
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response
from psycopg.rows import dict_row
from psycopg.sql import SQL
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.database import connect
from app.demo_market import reconcile
from app.platform_api import audit
from app.portfolio_analysis import analyze, export_csv
from app.workspace_access import authorize


class History(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=180)
    opening_date: date
    opening_cash: D = Field(gt=0, max_digits=16, decimal_places=2)


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: UUID
    day: date
    kind: Literal["buy", "sell", "deposit", "withdrawal", "fee", "dividend"]
    symbol: str | None = Field(default=None, max_length=40)
    quantity: D | None = Field(default=None, gt=0, max_digits=12, decimal_places=4)
    amount: D | None = Field(default=None, gt=0, max_digits=16, decimal_places=2)

    @model_validator(mode="after")
    def check(self):
        if self.kind in ("buy", "sell"):
            if not self.symbol or self.quantity is None or self.amount is not None:
                raise HTTPException(422, "Specify symbol and quantity")
        elif (
            self.amount is None or self.symbol is not None or self.quantity is not None
        ):
            raise HTTPException(422, "Specify a cash amount only")
        return self


def calculate(prices, events, benchmark):
    by_day = defaultdict(list)
    for event in events:
        by_day[event["day"]].append(event)
    if not events or by_day.keys() - prices.keys():
        raise HTTPException(422, "Missing observation date")
    units = defaultdict(D)
    basis = defaultdict(D)
    realized = income = fees = D(0)
    cash = D(0)
    previous = None
    last_close = None
    growth = peak = D(1)
    returns = []
    bench_returns = []
    points = []
    base = None
    start = min(by_day)
    for day in sorted(prices):
        if day < start:
            continue
        quotes = prices[day]
        if benchmark not in quotes:
            raise HTTPException(422, "Missing benchmark close")
        close = quotes[benchmark]
        base = base or close
        flow = D(0)
        for event in by_day[day]:
            kind = event["kind"]
            amount = event["amount"]
            if kind in ("buy", "sell"):
                symbol = event["symbol"]
                quantity = event["quantity"]
                if kind == "buy":
                    units[symbol] += quantity
                    basis[symbol] += amount
                else:
                    if quantity > units[symbol]:
                        raise HTTPException(422, "Insufficient units")
                    removed = (
                        basis[symbol]
                        if quantity == units[symbol]
                        else basis[symbol] * quantity / units[symbol]
                    )
                    realized += amount - removed
                    basis[symbol] -= removed
                    units[symbol] -= quantity
            elif kind == "fee":
                fees += amount
            elif kind == "dividend":
                income += amount
            delta = amount if kind in ("deposit", "sell", "dividend") else -amount
            cash += delta
            if kind in ("deposit", "withdrawal"):
                flow += delta
            if cash < 0:
                raise HTTPException(422, "Insufficient cash")
        if any(q and s not in quotes for s, q in units.items()):
            raise HTTPException(422, "Missing holding close")
        equity = cash + sum(q * quotes[s] for s, q in units.items() if q)
        if equity <= 0:
            raise HTTPException(422, "A positive balance is required")
        if previous is None:
            if equity != flow:
                raise HTTPException(422, "Start fees and income after opening day")
            daily = None
        else:
            daily = (equity - flow - previous) / previous
            if daily <= -1:
                raise HTTPException(422, "Invalid return base")
            growth *= 1 + daily
            peak = max(peak, growth)
            returns.append(daily)
            bench_returns.append(close / last_close - 1)
        points.append(
            dict(
                day=day,
                equity=str(equity),
                cash=str(cash),
                flow=str(flow),
                realized_pnl=str(realized),
                unrealized_pnl=str(equity - cash - sum(basis.values())),
                dividends=str(income),
                fees=str(fees),
                daily_pct=None if daily is None else float(100 * daily),
                total_pct=float(100 * (growth - 1)),
                benchmark_pct=float(100 * (close / base - 1)),
                drawdown_pct=float(100 * (growth / peak - 1)),
            )
        )
        previous = equity
        last_close = close
    sd = stdev(returns) if len(returns) > 1 else None
    beta = None
    if sd is not None:
        x, y = mean(bench_returns), mean(returns)
        den = sum((v - x) ** 2 for v in bench_returns)
        if den:
            beta = float(
                sum((v - x) * (r - y) for v, r in zip(bench_returns, returns)) / den
            )
    annual = D(252).sqrt()
    return dict(
        points=points,
        benchmark=benchmark,
        observations=len(returns),
        volatility_pct=None if sd is None else float(100 * sd * annual),
        sharpe=float(mean(returns) / sd * annual) if sd else None,
        beta=beta,
        max_drawdown_pct=min(p["drawdown_pct"] for p in points),
        holdings={k: str(v) for k, v in units.items() if v},
    )


def load_prices(conn, snapshot=None):
    rows = conn.execute(
        """SELECT s.data_snapshot_id,b.bar_time,i.symbol,i.instrument_id,b.close_price
        FROM data_snapshots s JOIN source_registry r USING(source_registry_id)
        JOIN price_bars b USING(data_snapshot_id) JOIN instruments i USING(instrument_id)
        JOIN exchanges e USING(exchange_id)
        WHERE s.workspace_id IS NULL AND s.data_mode='demo' AND s.dataset_type='daily_bars'
        AND r.enabled AND r.source_key='finsight.demo.v1' AND r.licence_status='research_only'
        AND ((%s::uuid IS NULL AND s.snapshot_status='current') OR
             (s.data_snapshot_id=%s AND s.snapshot_status IN ('current','superseded')))
        AND b.interval_code='1d' AND b.quality_status='valid' AND b.adjustment_type='raw'
        AND e.exchange_code='FSDEMO' AND b.currency_code='USD' ORDER BY b.bar_time""",
        (snapshot, snapshot),
    ).fetchall()
    if len({r[0] for r in rows}) != 1:
        raise HTTPException(422, "Missing unique demo snapshot")
    prices = defaultdict(dict)
    times = {}
    instruments = {}
    for sid, t, symbol, iid, price in rows:
        day = t.astimezone(UTC).date()
        prices[day][symbol] = price
        times[day] = t
        instruments[symbol] = iid
    return sid, dict(prices), times, instruments


def insert(conn, pid, actor, sid, t, iid, event, amount, price):
    conn.execute(
        """INSERT INTO portfolio_transactions(portfolio_id,created_by_user_id,
        data_snapshot_id,transaction_time,instrument_id,transaction_type,quantity,
        unit_price,gross_amount,currency_code,external_transaction_id,created_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'USD',%s,clock_timestamp())""",
        (
            pid,
            actor,
            sid,
            t,
            iid,
            event.kind,
            event.quantity,
            price,
            amount,
            str(event.reference),
        ),
    )


def open_history(conn, workspace, actor, body, request):
    authorize(conn, workspace, actor, "portfolios.transactions.write")
    sid, _, times, _ = load_prices(conn)
    if body.opening_date not in times:
        raise HTTPException(422, "Use a demo observation date")
    row = conn.execute(
        """INSERT INTO portfolios(workspace_id,owner_user_id,portfolio_name,base_currency,
        data_source_label,settings) VALUES (%s,%s,%s,'USD','Synthetic history','{"history":true}')
        ON CONFLICT DO NOTHING RETURNING portfolio_id""",
        (workspace, actor, body.name),
    ).fetchone()
    if not row:
        raise HTTPException(409, "Name in use")
    pid = row[0]
    opening = Entry(
        reference=pid, day=body.opening_date, kind="deposit", amount=body.opening_cash
    )
    insert(
        conn, pid, actor, sid, times[opening.day], None, opening, opening.amount, None
    )
    audit(conn, request, actor, "portfolio.open", "portfolio", pid, workspace=workspace)
    return {"portfolio_id": pid}


def load_history(conn, workspace, actor, pid, write=False):
    authorize(conn, workspace, actor, "market.read")
    authorize(
        conn,
        workspace,
        actor,
        "portfolios.transactions.write" if write else "portfolio-analytics.read",
    )
    if not conn.execute(
        SQL("""SELECT 1 FROM portfolios WHERE portfolio_id=%s AND workspace_id=%s
        AND owner_user_id=%s AND portfolio_status='active' AND settings @> '{"history":true}'""")
        + SQL(" FOR UPDATE" if write else " FOR SHARE"),
        (pid, workspace, actor),
    ).fetchone():
        raise HTTPException(404, "History unavailable")
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT t.data_snapshot_id,(transaction_time AT TIME ZONE 'UTC')::date AS day,
            external_transaction_id AS reference,transaction_type AS kind,i.symbol,quantity,gross_amount AS amount,
            unit_price FROM portfolio_transactions t LEFT JOIN instruments i USING(instrument_id)
            WHERE portfolio_id=%s ORDER BY transaction_time,t.created_at,t.portfolio_transaction_id""",
            (pid,),
        )
        events = cur.fetchall()
    if (
        not events
        or events[0]["data_snapshot_id"] is None
        or any(e["data_snapshot_id"] != events[0]["data_snapshot_id"] for e in events)
    ):
        raise HTTPException(409, "Portfolio source unavailable")
    return events, load_prices(conn, events[0]["data_snapshot_id"])


def verified_history(conn, workspace, actor, pid, write=False):
    """Require complete v3 prices and reconcile booked trades before new analyses."""
    events, market = load_history(conn, workspace, actor, pid, write)
    sid, prices, _, _ = market
    version = conn.execute(
        "SELECT source_version FROM data_snapshots WHERE data_snapshot_id=%s", (sid,)
    ).fetchone()
    if version and version[0] == "3" and not reconcile(conn, sid):
        raise HTTPException(409, "Snapshot integrity check failed")
    for e in events:
        if e["kind"] in ("buy", "sell"):
            close = prices.get(e["day"], {}).get(e["symbol"])
            if (
                close is None
                or close != e["unit_price"]
                or close * e["quantity"] != e["amount"]
            ):
                raise HTTPException(409, "Trade does not match the pinned close")
    return events, market


def history_routes(router, current_user):
    @router.post("/{portfolio_id}/transactions")
    def record(
        workspace_id: UUID,
        portfolio_id: UUID,
        body: Entry,
        request: Request,
        user=Depends(current_user),
    ):
        actor = user["user_id"]
        with connect() as conn:
            events, (sid, prices, times, ids) = load_history(
                conn, workspace_id, actor, portfolio_id, True
            )
            if body.day not in times:
                raise HTTPException(422, "Use a demo date")
            price = prices[body.day].get(body.symbol)
            if body.symbol and price is None:
                raise HTTPException(422, "Missing price")
            amount = body.amount if body.amount is not None else body.quantity * price
            event = dict(
                day=body.day,
                kind=body.kind,
                symbol=body.symbol,
                quantity=body.quantity,
                amount=amount,
            )
            for existing in events:
                if existing["reference"] == str(body.reference):
                    if any(existing[k] != v for k, v in event.items()):
                        raise HTTPException(409, "Reference already used")
                    return {"reference": body.reference}
            if body.day < events[-1]["day"]:
                raise HTTPException(422, "Append in date order")
            if body.day == events[0]["day"] and body.kind in ("fee", "dividend"):
                raise HTTPException(422, "Record income or fees after opening")
            calculate(prices, events + [event], "DEMOA")
            insert(
                conn,
                portfolio_id,
                actor,
                sid,
                times[body.day],
                ids.get(body.symbol),
                body,
                amount,
                price,
            )
            audit(
                conn,
                request,
                actor,
                "portfolio.record",
                "portfolio",
                portfolio_id,
                workspace=workspace_id,
            )
            return {"reference": body.reference}

    @router.get("/{portfolio_id}/performance")
    def performance(
        workspace_id: UUID,
        portfolio_id: UUID,
        benchmark: str = "DEMOA",
        user=Depends(current_user),
    ):
        with connect() as conn:
            events, (sid, prices, _, _) = load_history(
                conn, workspace_id, user["user_id"], portfolio_id
            )
            result = calculate(prices, events, benchmark)
            return {
                **result,
                "snapshot_id": sid,
                "events": [
                    {k: str(v) if isinstance(v, D) else v for k, v in e.items()}
                    for e in events
                ],
            }

    def period(conn, workspace, actor, pid, benchmark, start, end):
        events, (sid, prices, _, _) = load_history(conn, workspace, actor, pid)
        result = calculate(prices, events, benchmark)
        return {
            **analyze(prices, events, result["points"], benchmark, start, end),
            "snapshot_id": sid,
            "revision": len(events),
        }

    @router.get("/{portfolio_id}/attribution")
    def attribution(
        workspace_id: UUID,
        portfolio_id: UUID,
        benchmark: Literal["DEMOA", "DEMOB"] = "DEMOA",
        start: date | None = None,
        end: date | None = None,
        user=Depends(current_user),
    ):
        with connect() as conn:
            return period(
                conn, workspace_id, user["user_id"], portfolio_id, benchmark, start, end
            )

    @router.get("/{portfolio_id}/allocation")
    def allocation(
        workspace_id: UUID,
        portfolio_id: UUID,
        end: date | None = None,
        user=Depends(current_user),
    ):
        with connect() as conn:
            report = period(
                conn, workspace_id, user["user_id"], portfolio_id, "DEMOA", end, end
            )
            return {
                k: report[k]
                for k in (
                    "snapshot_id",
                    "end",
                    "allocation",
                    "equity",
                    "cash",
                    "equities",
                )
            }

    @router.post("/{portfolio_id}/analytics-export")
    def export(
        request: Request,
        workspace_id: UUID,
        portfolio_id: UUID,
        revision: int,
        benchmark: Literal["DEMOA", "DEMOB"] = "DEMOA",
        start: date | None = None,
        end: date | None = None,
        user=Depends(current_user),
    ):
        actor = user["user_id"]
        with connect() as conn:
            authorize(conn, workspace_id, actor, "portfolio-analytics.export")
            report = period(
                conn, workspace_id, actor, portfolio_id, benchmark, start, end
            )
            if report["revision"] != revision:
                raise HTTPException(
                    409, "Refresh the changed portfolio before exporting"
                )
            audit(
                conn,
                request,
                actor,
                "portfolio.analytics.export",
                "portfolio",
                portfolio_id,
                workspace=workspace_id,
            )
            return Response(
                export_csv(report),
                media_type="text/csv",
                headers={
                    "Cache-Control": "no-store",
                    "Content-Disposition": "attachment; filename=portfolio-analysis.csv",
                },
            )
