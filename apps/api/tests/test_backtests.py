from datetime import date, timedelta
from decimal import Decimal as D
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.backtests import Settings, Validation, simulate, validate_windows
from app.demo_market import ingest, DAYS


def params():
    return Settings(
        reference=uuid4(),
        symbol="DEMOA",
        benchmark="DEMOB",
        start=date(2026, 1, 5),
        end=date(2026, 1, 9),
        capital=100,
        window=2,
        fee_bps=60,
        slippage_bps=40,
    )


def test_next_close_costs_and_prefix():
    b = params()
    prices = {
        b.start + timedelta(days=i): dict(DEMOA=D(p), DEMOB=D(10 + i))
        for i, p in enumerate([10, 12, 11, 9, 20])
    }
    result = simulate(prices, b)
    assert [(x["day"], x["side"], x["quantity"]) for x in result["trades"]] == [
        ("2026-01-07", "buy", 9),
        ("2026-01-08", "sell", 9),
    ]
    assert D(result["costs"]) == D("1.80")
    assert D(result["return_pct"]) == D("-19.8")
    assert D(result["benchmark_pct"]) == 40
    prices[b.end]["DEMOA"] = D(1)
    assert simulate(prices, b)["trades"] == result["trades"]
    assert simulate(prices, b)["points"][:-1] == result["points"][:-1]
    del prices[b.start + timedelta(days=2)]
    with pytest.raises(HTTPException):
        simulate(prices, b)


def test_private_replay(accounts, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    ingest()
    (other, _), (user, _) = accounts
    w = user.post(
        "/api/v1/workspaces", json={"name": "Test", "slug": uuid4().hex}
    ).json()["workspace_id"]
    suffix = "?workspace_id=" + w
    base = "/api/v1/backtest-runs"
    body = params().model_dump(mode="json")
    body.update(start=str(min(DAYS)), end=str(max(DAYS)), capital="10000")
    response = user.post(base + suffix, json=body)
    assert response.status_code == 201, response.text
    rid = response.json()["run_id"]
    assert user.post(base + suffix, json=body).json() == response.json()
    assert user.post(base + suffix, json={**body, "window": 3}).status_code == 409
    url = base + "/" + rid
    result = user.get(url + suffix).json()
    assert len(result["points"]) == 90 and result["trades"]
    assert user.get(url + "/trades" + suffix).json() == result["trades"]
    assert user.get(url + "/equity-curve" + suffix).json() == result["points"]
    assert len(user.get(base + suffix).json()) == 1
    assert other.get(url + suffix).status_code in (403, 404)
    assert user.post(
        "/api/v1/workspaces/" + w + "/members",
        json={
            "email": other.get("/api/v1/users/me").json()["email"],
            "role": "standard_user",
        },
    ).is_success
    assert other.get(base + suffix).json() == []
    validation = {"holdout_start": str(DAYS[50]), "alternatives": [4, 8]}
    candidate = {**body, "reference": str(uuid4()), "validation": validation}
    second = user.post(base + suffix, json=candidate).json()["run_id"]
    pair = {"run_ids": [rid, second]}
    compare = base + "/compare" + suffix
    data = user.post(compare, json=pair).json()
    assert D(data["difference_pp"]) == 0
    saved = data["runs"][1]
    assert len(saved["validation"]["holdout"]["points"]) == 40
    assert len(saved["validation"]["candidates"]) == 3
    download = base + "/" + second + "/exports" + suffix
    exported = user.post(download)
    assert exported.json() == saved
    assert "attachment" in exported.headers["content-disposition"]
    assert other.post(download).status_code == 404
    assert other.post(compare, json=pair).status_code == 404
    assert user.post(compare, json={"run_ids": [rid, rid]}).status_code == 422
    third = user.post(
        base + suffix, json={**body, "reference": str(uuid4()), "start": str(DAYS[1])}
    ).json()["run_id"]
    assert user.post(compare, json={"run_ids": [rid, third]}).status_code == 422
    for path in ("", "/trades", "/equity-curve"):
        assert other.get(url + path + suffix).status_code == 404


def test_open_position_no_forced_sale_or_future_fill():
    b = params()
    prices = {
        b.start + timedelta(days=i): dict(DEMOA=D(p), DEMOB=D(10))
        for i, p in enumerate([10, 11, 12, 13, 10])
    }
    result = simulate(prices, b)
    assert len(result["trades"]) == 1 and result["open_units"] == 8
    assert D(result["points"][-1]["equity"]) == D("83.04")
    b.capital = D(1)
    flat = simulate(prices, b)
    assert not flat["trades"] and not D(flat["return_pct"])
    b.window = 5
    with pytest.raises(HTTPException):
        simulate(prices, b)


def test_selection_excludes_holdout_and_resets():
    b = params()
    b.start, b.end = DAYS[0], DAYS[19]
    b.validation = Validation(holdout_start=DAYS[10], alternatives=[5, 3])
    prices = {day: dict(DEMOA=D(10), DEMOB=D(12)) for day in DAYS[:20]}
    original = validate_windows(prices, b)
    assert original["selected_window"] == 2
    for i in range(10, 20):
        prices[DAYS[i]]["DEMOA"] = D(i)
    changed = validate_windows(prices, b)
    assert changed["candidates"] == original["candidates"]
    assert changed["selected_window"] == original["selected_window"]
    assert changed["holdout"]["trades"][0]["day"] == str(DAYS[12])
    assert changed["holdout"]["return_pct"] != original["holdout"]["return_pct"]
    for i, price in enumerate([10, 12, 11, 9, 9, 9, 9, 9, 9, 9]):
        prices[DAYS[i]]["DEMOA"] = D(price)
    longer = validate_windows(prices, b)
    assert longer["selected_window"] == 3
    assert longer["holdout"]["trades"][0]["day"] == str(DAYS[13])
    for alternatives in ([2], [3, 3], [10]):
        b.validation.alternatives = alternatives
        with pytest.raises(HTTPException):
            validate_windows(prices, b)
    b.validation = Validation(holdout_start=DAYS[4], alternatives=[4])
    with pytest.raises(HTTPException):
        validate_windows(prices, b)


def test_paper_exits_sizing_and_expanding_folds():
    b = params()
    b.allocation_pct = 50
    b.max_days = 1
    prices = {day: dict(DEMOA=D(10 + i), DEMOB=D(10)) for i, day in enumerate(DAYS)}
    b.start, b.end = DAYS[0], DAYS[-1]
    result = simulate(prices, b)
    assert result["trades"][0]["quantity"] == 4
    assert result["trades"][1]["reason"] == "holding limit"
    assert result["trades"][1]["day"] == str(DAYS[3])
    for point in result["points"]:
        assert D(point["cash"]) >= 0
        assert D(point["cash"]) + point["units"] * D(point["close"]) == D(
            point["equity"]
        )
    b.stop_pct = 5
    b.max_days = 0
    prices[DAYS[3]]["DEMOA"] = D(11)
    assert simulate(prices, b)["trades"][1]["reason"] == "stop loss"
    b.validation = Validation(holdout_start=DAYS[30], alternatives=[5, 8], folds=3)
    folds = validate_windows(prices, b)["folds"]
    assert [x["start"] for x in folds] == [str(DAYS[i]) for i in (30, 50, 70)]
    assert all(
        f["training_end"] < f["start"] and len(f["holdout"]["points"]) == 20
        for f in folds
    )
    prices[DAYS[60]]["DEMOA"] = D(1)
    changed = validate_windows(prices, b)["folds"]
    assert changed[0] == folds[0] and changed[1]["candidates"] == folds[1]["candidates"]
    b.validation.holdout_start = DAYS[-10]
    with pytest.raises(HTTPException):
        validate_windows(prices, b)


def test_versioned_monitor(accounts, monkeypatch):
    from app.database import connect
    from app.strategies import process_due_strategy

    monkeypatch.setenv("APP_ENV", "test")
    ingest()
    (other, _), (user, actor) = accounts
    w = user.post(
        "/api/v1/workspaces", json=dict(name="Paper", slug=uuid4().hex)
    ).json()["workspace_id"]
    assert user.post(
        "/api/v1/workspaces/" + w + "/members",
        json=dict(
            email=other.get("/api/v1/users/me").json()["email"], role="standard_user"
        ),
    ).is_success

    def url(path):
        return "/api/v1/" + path + "?workspace_id=" + w

    body = params().model_dump(mode="json")
    body.update(
        start=str(DAYS[0]),
        end=str(DAYS[-1]),
        capital="10000",
        allocation_pct=30,
        max_days=4,
        validation=dict(holdout_start=str(DAYS[30]), alternatives=[5], folds=3),
    )
    rid = user.post(url("backtest-runs"), json=body).json()["run_id"]
    publish = dict(name="A", run_id=rid)
    assert other.post(url("strategies"), json=publish).status_code == 404
    created = user.post(url("strategies"), json=publish).json()
    sid, v = created["strategy_id"], created["version_id"]
    assert other.get(url("strategies")).json() == []
    ready = url("strategies/" + sid + "/readiness-checks")
    assert user.post(ready, json=dict(version_id=v)).json()["ready"]
    assert other.post(ready, json=dict(version_id=v)).status_code == 404
    revision = url("strategies/" + sid + "/versions")
    spec = dict(run_id=rid, parent=v)
    assert user.post(revision, json=spec).json()["number"] == 2
    assert user.post(revision, json=spec).status_code == 409
    replay = {**body, "reference": str(uuid4()), "strategy_version_id": v}
    assert (
        user.post(url("backtest-runs"), json={**replay, "window": 4}).status_code == 409
    )
    for _ in range(2):
        replay["reference"] = str(uuid4())
        saved = user.post(url("backtest-runs"), json=replay).json()["run_id"]
        report = user.post(url("backtest-runs/" + saved + "/exports")).json()
        assert (
            report["strategy_version_id"] == v
            and len(report["validation"]["folds"]) == 3
        )
    signal = user.post(url("signals/runs"), json=dict(strategy_version_id=v)).json()
    assert signal["observation"]["day"] == str(DAYS[-1])
    endpoint = url("strategies/" + v + "/schedule")
    options = dict(minutes=15, enabled=True)
    assert other.post(endpoint, json=options).status_code == 404
    qid = user.post(endpoint, json=options).json()["schedule_id"]

    def due():
        with connect() as conn:
            conn.execute(
                "UPDATE workflow_schedules SET next_run_at=now()-interval '1 minute' WHERE workflow_schedule_id=%s",
                (qid,),
            )

    due()
    with connect() as lock:
        lock.execute(
            "SELECT 1 FROM workflow_schedules WHERE workflow_schedule_id=%s FOR UPDATE",
            (qid,),
        )
        assert not process_due_strategy()
    assert process_due_strategy()
    due()
    assert process_due_strategy()
    inbox = user.get(url("notifications")).json()
    assert len(inbox) == 1 and inbox[0]["payload"]["signal_id"] == signal["signal_id"]
    assert user.post(
        url("notifications/" + inbox[0]["notification_id"] + "/read")
    ).is_success
    assert other.get(url("notifications")).json() == []
    assert len(user.get(url("signals")).json()) == 1
    from app.demo_market import FixtureProvider
    from dataclasses import replace

    class Revised:
        def fetch(self):
            rows = FixtureProvider().fetch()
            rows[89] = replace(rows[89], close=10530)
            return rows

    try:
        updated = ingest(Revised())
        due()
        assert process_due_strategy()
        latest = user.get(url("strategies")).json()[1]["latest_scan"]
        assert latest["snapshot_id"] == str(updated)
        assert D(latest["observation"]["close"]) == D("105.30")
        pinned = user.post(url("signals/runs"), json=dict(strategy_version_id=v)).json()
        assert pinned == signal and pinned["snapshot_id"] != str(updated)
        replay["reference"] = str(uuid4())
        repeated = user.post(url("backtest-runs"), json=replay).json()["run_id"]
        copy = user.get(url("backtest-runs/" + repeated)).json()
        assert (
            copy["points"] == report["points"]
            and copy["snapshot_id"] == report["snapshot_id"]
        )
        assert len(user.get(url("notifications")).json()) == 2
    finally:
        ingest()
    with monkeypatch.context() as patch:

        def offline(*args):
            raise HTTPException(422, "Unavailable")

        patch.setattr("app.strategies.load_prices", offline)
        for i in range(3):
            due()
            assert process_due_strategy()
            latest = user.get(url("strategies")).json()[1]
            assert latest["latest_scan"]["failures"] == i + 1
            assert latest["schedule_status"] == ("enabled" if i < 2 else "paused")
    assert user.post(endpoint, json=options).is_success
    due()
    with connect() as conn:
        conn.execute(
            "UPDATE users SET account_status='disabled' WHERE user_id=%s", (actor,)
        )
    assert process_due_strategy()
    with connect() as conn:
        assert conn.execute(
            "SELECT schedule_status FROM workflow_schedules WHERE workflow_schedule_id=%s",
            (qid,),
        ).fetchone() == ("paused",)
