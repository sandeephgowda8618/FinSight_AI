"""Immutable personal manual valuations against one synthetic USD snapshot."""

from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.database import connect
from app.activity_import import import_routes
from app.performance import History, open_history, history_routes
from app.platform_api import audit
from app.workspace_access import authorize


class Holding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instrument_id: UUID
    quantity: Decimal = Field(gt=0, max_digits=12, decimal_places=4)
    average_cost: Decimal | None = Field(
        default=None, ge=0, max_digits=12, decimal_places=4
    )


class Manual(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=180)
    cash: Decimal = Field(ge=0, max_digits=16, decimal_places=2)
    holdings: list[Holding] = Field(min_length=1, max_length=50)

    @field_validator("holdings")
    @classmethod
    def distinct(cls, values):
        if len({h.instrument_id for h in values}) != len(values):
            raise ValueError("Duplicate instrument")
        return values


def build_portfolios(current_user, check_origin):
    router = APIRouter(
        prefix="/api/v1/portfolios", dependencies=[Depends(check_origin)]
    )

    @router.post("", status_code=201)
    def create(
        workspace_id: UUID,
        body: Manual | History,
        request: Request,
        user=Depends(current_user),
    ):
        actor = user["user_id"]
        with connect() as conn:
            authorize(conn, workspace_id, actor, "portfolios.write")
            authorize(conn, workspace_id, actor, "market.read")
            if isinstance(body, History):
                return open_history(conn, workspace_id, actor, body, request)
            ids = [h.instrument_id for h in body.holdings]
            quotes = conn.execute(
                """SELECT i.instrument_id,b.close_price,s.data_snapshot_id,s.as_of_at
                FROM instruments i JOIN exchanges e USING(exchange_id) JOIN price_bars b USING(instrument_id)
                JOIN data_snapshots s USING(data_snapshot_id) JOIN source_registry r USING(source_registry_id)
                WHERE i.instrument_id=ANY(%s) AND e.exchange_code='FSDEMO' AND e.is_active
                AND i.listing_status='active' AND i.currency_code='USD' AND b.currency_code='USD'
                AND s.workspace_id IS NULL AND s.data_mode='demo' AND s.snapshot_status='current'
                AND s.dataset_type='daily_bars' AND r.source_key='finsight.demo.v1'
                AND r.enabled AND r.licence_status='research_only' AND b.bar_time=s.as_of_at
                AND b.quality_status='valid' AND b.interval_code='1d' AND b.adjustment_type='raw'
                FOR SHARE OF s,r""",
                (ids,),
            ).fetchall()
            if (
                len(quotes) != len(ids)
                or len({q[2] for q in quotes}) != 1
                or {q[0] for q in quotes} != set(ids)
            ):
                raise HTTPException(422, "Every position needs a current demo close")
            prices = {q[0]: q[1] for q in quotes}
            snapshot, as_of = quotes[0][2:]
            positions = []
            for h in body.holdings:
                price = prices[h.instrument_id]
                value = price * h.quantity
                cost = None if h.average_cost is None else h.average_cost * h.quantity
                positions.append(
                    (h, price, value, cost, None if cost is None else value - cost)
                )
            market = sum(p[2] for p in positions)
            equity = market + body.cash
            pnl = (
                None
                if any(p[4] is None for p in positions)
                else sum(p[4] for p in positions)
            )
            row = conn.execute(
                """INSERT INTO portfolios(workspace_id,owner_user_id,portfolio_name,base_currency,data_source_label)
                VALUES (%s,%s,%s,'USD','Synthetic demo') ON CONFLICT DO NOTHING RETURNING portfolio_id""",
                (workspace_id, actor, body.name),
            ).fetchone()
            if not row:
                raise HTTPException(409, "Name in use")
            pid = row[0]
            sid = conn.execute(
                """INSERT INTO portfolio_snapshots(portfolio_id,data_snapshot_id,as_of_at,total_market_value,
                cash_value,total_equity_value,unrealized_pnl,base_currency)
                VALUES (%s,%s,%s,%s,%s,%s,%s,'USD') RETURNING portfolio_snapshot_id""",
                (pid, snapshot, as_of, market, body.cash, equity, pnl),
            ).fetchone()[0]
            for h, price, value, cost, profit in positions:
                conn.execute(
                    """INSERT INTO portfolio_positions(portfolio_snapshot_id,instrument_id,quantity,
                average_cost,market_price,market_value,cost_basis,unrealized_pnl,portfolio_weight,currency_code)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'USD')""",
                    (
                        sid,
                        h.instrument_id,
                        h.quantity,
                        h.average_cost,
                        price,
                        value,
                        cost,
                        profit,
                        value / equity,
                    ),
                )
            audit(
                conn,
                request,
                actor,
                "portfolio.create",
                "portfolio",
                pid,
                workspace=workspace_id,
            )
            return {"portfolio_id": pid, "portfolio_snapshot_id": sid}

    def read(workspace, actor, pid=None):
        with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
            authorize(conn, workspace, actor, "portfolios.read")
            authorize(conn, workspace, actor, "market.read")
            cur.execute(
                """SELECT p.portfolio_id,p.portfolio_name AS name,s.portfolio_snapshot_id,
                s.as_of_at,s.data_snapshot_id,s.cash_value::text,s.total_market_value::text,
                s.total_equity_value::text,s.unrealized_pnl::text,s.base_currency,d.data_mode,r.display_name AS source,
                i.symbol,h.quantity::text,h.market_price::text,h.average_cost::text,h.market_value::text,
                h.portfolio_weight::text,h.unrealized_pnl::text AS position_pnl
                FROM portfolios p JOIN portfolio_snapshots s USING(portfolio_id)
                JOIN data_snapshots d USING(data_snapshot_id) JOIN source_registry r USING(source_registry_id)
                JOIN portfolio_positions h USING(portfolio_snapshot_id) JOIN instruments i USING(instrument_id)
                WHERE p.owner_user_id=%s AND p.workspace_id=%s AND (%s::uuid IS NULL OR p.portfolio_id=%s)
                AND d.data_mode='demo' AND d.workspace_id IS NULL AND r.enabled
                AND r.source_key='finsight.demo.v1' AND r.licence_status='research_only'
                ORDER BY p.created_at DESC,i.symbol""",
                (actor, workspace, pid, pid),
            )
            result = {}
            for row in cur:
                holding = {
                    key: row.pop(key)
                    for key in (
                        "symbol",
                        "quantity",
                        "market_price",
                        "average_cost",
                        "market_value",
                        "portfolio_weight",
                        "position_pnl",
                    )
                }
                result.setdefault(
                    row["portfolio_snapshot_id"], {**row, "positions": []}
                )["positions"].append(holding)
            return list(result.values())

    @router.get("")
    def list_all(workspace_id: UUID, history: bool = False, user=Depends(current_user)):
        if history:
            actor = user["user_id"]
            with connect() as conn, conn.cursor(row_factory=dict_row) as cur:
                authorize(conn, workspace_id, actor, "portfolios.read")
                cur.execute(
                    """SELECT portfolio_id,portfolio_name AS name FROM portfolios
                    WHERE workspace_id=%s AND owner_user_id=%s AND portfolio_status='active'
                    AND settings @> '{"history":true}' ORDER BY created_at DESC""",
                    (workspace_id, actor),
                )
                return cur.fetchall()
        return read(workspace_id, user["user_id"])

    @router.get("/{portfolio_id}")
    def detail(workspace_id: UUID, portfolio_id: UUID, user=Depends(current_user)):
        rows = read(workspace_id, user["user_id"], portfolio_id)
        if not rows:
            raise HTTPException(404, "Portfolio unavailable")
        return rows[0]

    history_routes(router, current_user)
    import_routes(router, current_user)
    return router
