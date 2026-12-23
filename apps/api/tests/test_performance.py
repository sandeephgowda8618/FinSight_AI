from decimal import Decimal as D
from uuid import uuid4

import pytest

from app.demo_market import ingest
from app.performance import calculate


def test_risk_and_cash_flow_alignment():
    prices = {d: {"X": D(p)} for d, p in enumerate((100, 110, 99))}
    events = [
        dict(day=0, amount=D(100), kind="deposit"),
        dict(day=0, amount=D(100), kind="buy", symbol="X", quantity=D(1)),
        dict(day=1, amount=D(110), kind="deposit"),
        dict(day=1, amount=D(110), kind="buy", symbol="X", quantity=D(1)),
    ]
    result = calculate(prices, events, "X")
    assert result["points"][-1]["total_pct"] == -1
    assert result["points"][-1]["benchmark_pct"] == -1
    assert result["max_drawdown_pct"] == -10
    assert result["beta"] == 1 and result["sharpe"] == 0
    assert result["volatility_pct"] == pytest.approx(100 * (0.02 * 252) ** 0.5)
    flat = calculate(prices, [events[0]], "X")
    assert flat["sharpe"] is None and flat["volatility_pct"] == 0


def test_history_access_and_replay(accounts, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    ingest()
    (other, _), (user, _) = accounts
    ws = "/api/v1/workspaces"
    wid = user.post(ws, json={"name": "Test", "slug": uuid4().hex}).json()[
        "workspace_id"
    ]
    target = {
        "email": other.get("/api/v1/users/me").json()["email"],
        "role": "standard_user",
    }
    assert user.post(ws + "/" + wid + "/members", json=target).is_success
    query = "?workspace_id=" + wid
    path = "/api/v1/portfolios"
    body = {"name": "Example", "opening_date": "2026-01-05", "opening_cash": "200"}
    assert (
        user.post(path + query, json={**body, "opening_date": "2026-01-04"}).status_code
        == 422
    )
    pid = user.post(path + query, json=body).json()["portfolio_id"]
    assert user.get(path + query + "&history=true").json()[0]["portfolio_id"] == pid
    assert other.get(path + query + "&history=true").json() == []
    perf = path + "/" + pid + "/performance" + query
    tx = path + "/" + pid + "/transactions" + query
    buy = dict(
        kind="buy",
        symbol="DEMOA",
        day=body["opening_date"],
        quantity="2",
        reference=str(uuid4()),
    )
    assert other.get(perf).status_code == 404
    assert other.post(tx, json=buy).status_code == 404
    assert user.post(tx, json={**buy, "quantity": 3}).status_code == 422
    assert user.post(tx, json={**buy, "kind": "sell"}).status_code == 422
    assert user.post(tx, json=buy).is_success
    assert user.post(tx, json=buy).is_success
    assert user.post(tx, json={**buy, "quantity": 1}).status_code == 409
    data = user.get(perf + "&benchmark=DEMOB").json()
    details = path + "/" + pid
    attribution = details + "/attribution" + query
    allocation = details + "/allocation" + query
    export = details + "/analytics-export" + query + "&revision=2"
    assert other.get(attribution).status_code == 404
    assert other.get(allocation).status_code == 404
    assert other.post(export).status_code == 404
    assert user.get(attribution + "&start=2026-01-06&end=2026-01-05").status_code == 422
    report = user.get(attribution).json()
    assert D(report["net"]) == D("10.5")
    assert report["var_pct"] is None
    assert user.get(allocation).json()["allocation"][0]["weight_pct"] == 100
    csv = user.post(export)
    assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
    assert "contribution,DEMOA,pnl,10.50" in csv.text and "Example" not in csv.text
    assert csv.headers["cache-control"] == "no-store"
    assert len(data["events"]) == 2
    assert data["points"][-1]["total_pct"] == 5.25
    assert data["points"][-1]["benchmark_pct"] == -2.5
    assert data["volatility_pct"] is None
    assert user.get(perf + "&benchmark=DEMOC").status_code == 422
    assert user.post(
        tx, json={**buy, "reference": str(uuid4()), "kind": "sell", "day": "2026-01-06"}
    ).is_success
    for kind, amount in [("fee", 2), ("dividend", 1), ("withdrawal", 50)]:
        assert user.post(
            tx,
            json=dict(
                day="2026-01-06", reference=str(uuid4()), kind=kind, amount=amount
            ),
        ).is_success
    data = user.get(perf).json()
    assert user.post(export).status_code == 409
    assert D(data["points"][-1]["cash"]) == D("159.50")
    assert data["points"][-1]["total_pct"] == 4.75
    assert D(data["points"][-1]["realized_pnl"]) == D("10.50")
    assert D(data["points"][-1]["unrealized_pnl"]) == 0
    assert user.post(tx, json={**buy, "reference": str(uuid4())}).status_code == 422


def test_weighted_cost_with_partial_sale():
    prices = {i: {"X": D(p)} for i, p in enumerate([10, 20, 25])}
    events = [
        dict(day=0, amount=D(100), kind="deposit"),
        dict(day=0, amount=D(20), kind="buy", symbol="X", quantity=D(2)),
        dict(day=1, amount=D(40), kind="buy", symbol="X", quantity=D(2)),
        dict(day=2, amount=D(25), kind="sell", symbol="X", quantity=D(1)),
    ]
    result = calculate(prices, events, "X")["points"][-1]
    assert D(result["realized_pnl"]) == 10
    assert D(result["unrealized_pnl"]) == 30
    assert D(result["equity"]) == 140


def test_tail_mass_and_pairwise_alignment():
    from app.portfolio_analysis import tail_loss, pair_stats

    losses = [-D(i) / 100 for i in range(1, 22)]
    assert tail_loss(losses[:19]) == {"var_pct": None, "es_pct": None}
    assert tail_loss(losses[:20]) == {"var_pct": 19, "es_pct": 20}
    assert tail_loss(losses)["es_pct"] == pytest.approx(440 / 21)
    prices = {
        i: {"A": D(a), "B": D(b), "C": D(1)}
        for i, (a, b) in enumerate([(100, 100), (110, 90), (99, 99)])
    }
    assert pair_stats(prices, [0, 1, 2], "A", "B") == {"n": 2, "value": -1}
    assert pair_stats(prices, [0, 1, 2], "A", "C")["value"] is None
    del prices[1]["B"]
    assert pair_stats(prices, [0, 1, 2], "A", "B") == {"n": 0, "value": None}


def test_period_reconciliation_and_cash_flows():
    from app.portfolio_analysis import analyze

    prices = {
        i: {"X": D(x), "Y": D(y)}
        for i, (x, y) in enumerate([(10, 20), (12, 19), (11, 21)])
    }
    events = [
        dict(day=0, kind="deposit", amount=D(100)),
        dict(day=0, kind="buy", symbol="X", quantity=D(3), amount=D(30)),
        dict(day=0, kind="buy", symbol="Y", quantity=D(1), amount=D(20)),
        dict(day=1, kind="deposit", amount=D(50)),
        dict(day=1, kind="sell", symbol="X", quantity=D(3), amount=D(36)),
        dict(day=2, kind="fee", amount=D(1)),
    ]
    points = calculate(prices, events, "Y")["points"]
    report = analyze(prices, events, points, "Y")
    assert report["contributions"] == [
        {"symbol": "X", "pnl": "6"},
        {"symbol": "Y", "pnl": "1"},
    ]
    assert report["net"] == "6" and report["cash"] == "135"
    assert sum(a["weight_pct"] for a in report["allocation"]) == pytest.approx(100)
    sub = analyze(prices, events, points, "Y", 1, 2)
    assert sub["net"] == "1" and sub["external_flow"] == "0"
    assert sub["series"][0]["total_pct"] == 0
    assert sub["series"][-1]["total_pct"] == pytest.approx(100 / 155)
    assert sub["contributions"] == [{"symbol": "Y", "pnl": "2"}]
