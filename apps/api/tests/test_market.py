from decimal import Decimal
from uuid import uuid4

import pytest
from app.demo_market import ingest
from app.database import connect


def test_demo_production_guard(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(RuntimeError):
        ingest()


def test_watchlist_lifecycle(accounts, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    snap = ingest()
    assert snap == ingest()
    with connect() as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM price_bars WHERE data_snapshot_id=%s", (snap,)
            ).fetchone()[0]
            == 180
        )
    (other, _), (user, _) = accounts
    ws = "/api/v1/workspaces"
    wid = user.post(ws, json={"name": "Test", "slug": uuid4().hex}).json()[
        "workspace_id"
    ]
    query = "?workspace_id=" + wid
    path = "/api/v1/watchlists"
    lists = path + query
    directory = "/api/v1/instruments" + query
    assert other.get(directory).status_code == 403
    target = {
        "email": other.get("/api/v1/users/me").json()["email"],
        "role": "standard_user",
    }
    assert user.post(ws + "/" + wid + "/members", json=target).is_success
    assert user.post(lists, json={"name": " "}).status_code == 422
    first = user.post(lists, json={"name": "First"}).json()["watchlist_id"]
    second = user.post(lists, json={"name": "Second"}).json()["watchlist_id"]
    assert user.post(lists, json={"name": "First"}).status_code == 409
    item = path + "/" + second
    assert other.get(lists).json() == []
    assert other.delete(item + query).status_code == 404
    assert (
        user.patch(
            item + query, json={"display_order": 0, "name": "Renamed"}
        ).status_code
        == 204
    )
    assert user.patch(item + query, json={"name": "First"}).status_code == 409
    assert user.get(lists).json()[1]["watchlist_id"] == first
    assert len(user.get(directory + "&q=alder").json()) == 1
    ids = {r["symbol"]: r["instrument_id"] for r in user.get(directory).json()}
    profile = "/api/v1/instruments/" + ids["DEMOA"]
    assert user.get(profile + query).json()["symbol"] == "DEMOA"
    history = profile + "/bars" + query
    assert user.get(history + "&interval=1h").status_code == 422
    assert user.get(history + "&start=2026-01-06&end=2026-01-05").status_code == 422
    day = user.get(history + "&start=2026-01-05&end=2026-01-05").json()
    assert len(day) == 1 and Decimal(day[0]["close_price"]) == 100
    assert user.get(history + "&start=2026-01-07").json() == []
    for iid in ids.values():
        assert (
            user.post(item + "/items" + query, json={"instrument_id": iid}).status_code
            == 204
        )
        assert (
            user.post(item + "/items" + query, json={"instrument_id": iid}).status_code
            == 409
        )
    data = user.get(lists).json()[0]
    assert data["name"] == "Renamed"
    bars = {x["symbol"]: x for x in data["items"]}
    assert Decimal(bars["DEMOA"]["percent_change"]) == Decimal("5.25")
    assert Decimal(bars["DEMOB"]["change"]) == -2
    assert Decimal(bars["DEMOB"]["volume"]) == 0
    assert bars["DEMOC"]["price"] is None
    assert bars["DEMOA"]["data_snapshot_id"] == str(snap)
    assert user.delete(item + "/items/" + ids["DEMOA"] + query).status_code == 204
    assert len(user.get(lists).json()[0]["items"]) == 2
    assert user.delete(item + query).status_code == 204
    assert user.get(lists).json()[0]["display_order"] == 0


def test_trailing_indicators():
    from app.indicators import annotate

    rows = annotate(
        [{"close_price": str(i), "volume": str(i)} for i in range(1, 41)], 3
    )
    assert rows[1]["indicators"]["ema"] is None
    assert rows[2]["indicators"]["sma"] == "2.000000"
    assert rows[2]["indicators"]["lower"] == "0.367007"
    assert rows[2]["indicators"]["upper"] == "3.632993"
    assert rows[3]["indicators"]["ema"] == "3.000000"
    assert rows[3]["indicators"]["rsi"] == "100.000000"
    assert rows[3]["indicators"]["volume_sma"] == "3.000000"
    assert rows[32]["indicators"]["signal"] is None
    assert (
        rows[33]["indicators"]["signal"] == rows[33]["indicators"]["macd"] == "7.000000"
    )


def test_comparison_and_private_portfolio(accounts, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    snap = ingest()
    (other, _), (user, _) = accounts
    ws = "/api/v1/workspaces"
    wid = user.post(ws, json={"name": "Test", "slug": uuid4().hex}).json()[
        "workspace_id"
    ]
    query = "?workspace_id=" + wid
    target = {
        "email": other.get("/api/v1/users/me").json()["email"],
        "role": "standard_user",
    }
    assert user.post(ws + "/" + wid + "/members", json=target).is_success
    base = "/api/v1/instruments"
    a, b, c = [i["instrument_id"] for i in user.get(base + query).json()]
    url = base + "/compare" + query + "&instrument_id=" + a + "&instrument_id="
    assert user.get(url + a).status_code == 422
    assert user.get(url + c).json()["series"] == []
    values = user.get(url + b + "&start=2026-01-05").json()
    assert [r["return_pct"] for r in values["series"]] == ["5.250000", "-2.500000"]
    bars = base + "/" + a + "/bars" + query
    full = user.get(bars).json()
    assert len(full) == 90 and full[-1]["indicators"]["sma"]
    assert user.get(bars + "&start=2026-01-06").json() == full[-1:]
    path = "/api/v1/portfolios"
    data = {
        "name": "Example",
        "cash": "11.50",
        "holdings": [
            {"instrument_id": a, "quantity": "2", "average_cost": "100"},
            {"instrument_id": b, "quantity": "1", "average_cost": "80"},
        ],
    }
    for bad in [
        [{"instrument_id": c, "quantity": 1}],
        data["holdings"] * 2,
        [{"instrument_id": a, "quantity": -1}],
    ]:
        assert (
            user.post(path + query, json={**data, "holdings": bad}).status_code == 422
        )
    pid = user.post(path + query, json=data).json()["portfolio_id"]
    assert user.post(path + query, json=data).status_code == 409
    assert other.get(path + query).json() == []
    assert other.get(path + "/" + pid + query).status_code == 404
    item = user.get(path + "/" + pid + query).json()
    assert item["data_snapshot_id"] == str(snap)
    assert Decimal(item["total_equity_value"]) == 300
    assert Decimal(item["unrealized_pnl"]) == Decimal("8.50")
    assert Decimal(item["positions"][1]["portfolio_weight"]) == Decimal("0.26")
    data["name"] = "No cost"
    data["holdings"][0].pop("average_cost")
    assert user.post(path + query, json=data).status_code == 201
    assert user.get(path + query).json()[0]["unrealized_pnl"] is None
