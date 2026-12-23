from uuid import uuid4

from app.demo_market import DAYS, ingest
from app.database import connect


def test_screen_versions_rules_signals_and_privacy(accounts, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    ingest()
    (other, _), (client, _) = accounts
    base = "/api/v1/"
    w = client.post(
        base + "workspaces", json={"name": "Demo", "slug": uuid4().hex}
    ).json()["workspace_id"]
    assert client.post(
        base + "workspaces/" + w + "/members",
        json={
            "email": other.get(base + "users/me").json()["email"],
            "role": "standard_user",
        },
    ).is_success

    def path(route):
        return base + route + "?workspace_id=" + w

    screens = path("screens")
    runs = path("screen-runs")
    signals = path("signals")
    rule = dict(
        name="Rising",
        logic="all",
        conditions=[
            dict(metric="return_pct", op="gte", value="5.25"),
            dict(metric="volume", op="lte", value=0),
        ],
    )
    assert client.post(screens, json={**rule, "conditions": []}).status_code == 422
    saved = client.post(screens, json=rule).json()
    assert client.post(screens, json=rule).status_code == 409
    run = {**saved, "reference": str(uuid4())}
    first = client.post(runs, json=run).json()
    assert client.post(runs, json=run).json() == first
    original = path("screen-runs/" + first["run_id"])
    assert client.get(original).json()["matches"] == []
    edit = path("screens/" + saved["screen_id"])
    change = {**rule, "version": 1, "logic": "any", "name": "Either"}
    assert client.patch(edit, json=change).json()["version"] == 2
    assert client.patch(edit, json=change).status_code == 409
    assert client.post(runs, json={**run, "reference": str(uuid4())}).status_code == 409
    assert client.post(runs, json=run).json() == first
    assert client.get(original).json()["parameters"]["name"] == "Rising"
    second = client.post(
        runs, json={**saved, "reference": str(uuid4()), "version": 2}
    ).json()
    result = client.get(path("screen-runs/" + second["run_id"])).json()
    assert result["parameters"]["excluded"] == ["DEMOC"]
    assert [r["symbol"] for r in result["matches"]] == ["DEMOA", "DEMOB"]
    assert result["matches"][1]["matched_conditions"]["flags"] == [False, True]
    assert len(client.get(runs).json()) == 2
    assert len(client.get(signals).json()) == 2
    assert (
        other.get(signals).json()
        == other.get(screens).json()
        == other.get(runs).json()
        == []
    )
    assert other.post(runs, json=run).status_code == 404
    assert other.get(original).status_code == 404
    sid = client.get(signals).json()[0]["signal_id"]
    ack = path("signals/" + sid + "/acknowledge")
    assert other.post(ack).status_code == 404
    for _ in range(2):
        assert client.post(ack).json()["status"] == "acknowledged"
    with connect() as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM signal_status_history WHERE signal_id=%s", (sid,)
            ).fetchone()[0]
            == 2
        )
    bt = client.post(
        path("backtest-runs"),
        json=dict(
            reference=str(uuid4()),
            symbol="DEMOA",
            benchmark="DEMOB",
            start=str(DAYS[0]),
            end=str(DAYS[-1]),
            window=2,
            fee_bps=0,
            slippage_bps=0,
            capital=1000,
        ),
    ).json()
    version = client.get(path("backtest-runs/" + bt["run_id"])).json()[
        "strategy_version_id"
    ]
    endpoint = path("signals/runs")
    body = {"strategy_version_id": version}
    assert other.post(endpoint, json=body).status_code == 404
    result = client.post(endpoint, json=body).json()
    assert client.post(endpoint, json=body).json() == result
    rows = client.get(signals).json()
    assert len(rows) == 3 and rows[0]["direction"] == "long"
    assert rows[0]["observed_inputs"]["day"] == str(DAYS[-1])
    assert other.get(signals).json() == []


def test_moving_average_and_partial_coverage():
    from decimal import Decimal
    from app.screens import Screen, evaluate

    prices = {
        day: {"DEMOA": Decimal(n), "DEMOB": Decimal(5)}
        for day, n in zip(DAYS[-5:], [1, 2, 3, 4, 5])
    }
    del prices[DAYS[-4]]["DEMOB"]
    screen = Screen(
        name="Gap",
        logic="all",
        conditions=[
            {"metric": "sma_gap_pct", "op": "gte", "value": 60},
            {"metric": "close", "op": "lte", "value": 5},
        ],
    )
    matches, missing = evaluate(prices, {}, screen)
    assert missing == ["DEMOB", "DEMOC"]
    assert [row["symbol"] for row in matches] == ["DEMOA"]
    assert matches[0]["flags"] == [True, True]
    screen.logic = "any"
    matches, missing = evaluate(prices, {}, screen)
    assert [row["symbol"] for row in matches] == ["DEMOA", "DEMOB"]
    assert matches[1]["flags"] == [None, True]
    assert missing == ["DEMOC"]
