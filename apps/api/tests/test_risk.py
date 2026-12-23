import csv
from decimal import Decimal as D
from io import StringIO
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.activity_import import parse
from app.demo_market import ingest
from app.database import connect
from app.risk import Scenario, stress

HEADER = "reference,day,kind,symbol,quantity,amount\n"


def test_shock_boundaries():
    s = Scenario(
        reference=uuid4(), demoa=-100, demob=50, loss_limit=40, weight_limit=50
    )
    base = {"equity": "100", "positions": []}
    assert D(stress(base, s)["stressed"]) == 100
    base["positions"] = [
        dict(symbol="DEMOA", value="50"),
        dict(symbol="DEMOB", value="20"),
    ]
    result = stress(base, s)
    assert D(result["pnl"]) == -40 and not result["exceeds_loss"]
    assert not any(p["overweight"] for p in result["positions"])
    row = f"{uuid4()},2026-01-05,buy,DEMOA,1,\n"
    for bad in (
        "",
        HEADER,
        HEADER + row * 2,
        HEADER + row.replace("buy", "short"),
        HEADER + row.replace(",1,", ",NaN,"),
    ):
        with pytest.raises(HTTPException):
            parse(bad)


def test_private_import_and_risk(accounts, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    ingest()
    (other, _), (user, _) = accounts
    ws = "/api/v1/workspaces"
    w = user.post(ws, json={"name": "Risk", "slug": uuid4().hex}).json()["workspace_id"]
    assert user.post(
        ws + "/" + w + "/members",
        json={
            "email": other.get("/api/v1/users/me").json()["email"],
            "role": "standard_user",
        },
    ).is_success
    q = "?workspace_id=" + w
    portfolios = "/api/v1/portfolios"
    pid = user.post(
        portfolios + q,
        json=dict(name="Book", opening_date="2026-01-05", opening_cash="200"),
    ).json()["portfolio_id"]
    base = portfolios + "/" + pid
    url = base + "/transactions/import" + q
    tx = HEADER + f"{uuid4()},2026-01-05,buy,DEMOA,1,\n{uuid4()},2026-01-06,fee,,,5\n"

    def send(text=tx, **kw):
        return user.post(url, json=dict(csv_text=text, **kw))

    assert other.post(url, json={"csv_text": tx}).status_code == 404
    for bad in (
        tx.replace("DEMOA", "DEMOC"),
        tx.replace(",,,5", ",,,150"),
        tx.replace("01-06", "01-04"),
    ):
        assert send(bad).status_code == 422
    preview = send().json()
    assert (
        not preview["committed"]
        and D(preview["cash"]) == 95
        and D(preview["equity"]) == D("200.25")
    )
    assert (
        send(tx.replace(",,,5", ",,,6"), preview=preview["preview"]).status_code == 409
    )
    assert len(user.get(base + "/performance" + q).json()["events"]) == 1
    assert send(preview=preview["preview"]).json()["committed"]
    assert send().status_code == 409
    path = "/api/v1/risk-runs"
    scenario = dict(
        reference=str(uuid4()), demoa=-20, demob=10, weight_limit=50, loss_limit=10
    )
    args = dict(
        portfolio_id=pid,
        revision=3,
        end="2026-01-06",
        benchmark="DEMOB",
        scenario=scenario,
    )

    def create(**kw):
        return user.post(path + q, json={**args, **kw})

    assert create(revision=2).status_code == 409
    assert create(scenario={**scenario, "demoa": -101}).status_code == 422
    assert create(end="2026-01-04").status_code == 422
    rid = create().json()["run_id"]
    assert create().json()["run_id"] == rid
    assert create(benchmark="DEMOA").status_code == 409
    run = path + "/" + rid
    assert other.get(run + q).status_code == 404
    assert other.get(path + q + "&portfolio_id=" + pid).json() == []
    report = user.get(run + q).json()
    assert report["benchmark_pct"] == -2.5 and D(report["equity"]) == D("200.25")
    assert len(user.get(run + "/time-series" + q).json()) == 2
    tests = run + "/stress-tests" + q
    assert other.get(tests + "&format=csv").status_code == 404
    result = user.get(tests).json()[0]
    assert result["exceeds_loss"] and result["positions"][0]["overweight"]
    assert D(result["pnl"]) == D("-21.05") and D(result["stressed"]) == D("179.20")
    spec = dict(title="Saved scenario", scenario_count=1)
    save = run + "/reports" + q
    assert other.post(save, json=spec).status_code == 404
    saved = user.post(save, json=spec).json()["report_id"]
    frozen = "/api/v1/reports/" + saved + "/exports" + q + "&format=json"
    before = user.post(frozen)
    assert before.json()["report_type"] == "risk_analysis"
    assert "179.20" in before.text
    assert other.post(frozen).status_code == 404
    second = {**scenario, "reference": str(uuid4()), "demoa": 0}
    for _ in range(2):
        assert D(user.post(tests, json=second).json()["pnl"]) == 0
    assert user.post(tests, json={**second, "demoa": 1}).status_code == 409
    assert user.post(save, json=spec).status_code == 409
    assert user.post(frozen).content == before.content
    rows = list(csv.DictReader(StringIO(user.get(tests + "&format=csv").text)))
    assert len(rows) == 2 and D(rows[0]["stressed_usd"]) == D("179.2")
    extra = HEADER + f"{uuid4()},2026-01-06,deposit,,,10\n"
    key = send(extra).json()["preview"]
    assert user.post(
        base + "/transactions" + q,
        json=dict(reference=str(uuid4()), day="2026-01-06", kind="deposit", amount=10),
    ).is_success
    assert send(extra, preview=key).status_code == 409
    assert user.get(run + q).json() == report
    earlier = create(revision=4, end="2026-01-05", scenario=second).json()["run_id"]
    assert D(user.get(path + "/" + earlier + q).json()["equity"]) == 200

    with connect() as conn:
        conn.execute(
            "UPDATE portfolio_transactions SET gross_amount=gross_amount+1 WHERE portfolio_id=%s AND transaction_type='buy'",
            (pid,),
        )
    try:
        assert (
            create(
                revision=4, scenario={**second, "reference": str(uuid4())}
            ).status_code
            == 409
        )
        assert send(extra).status_code == 409
        assert user.get(run + q).json() == report
    finally:
        with connect() as conn:
            conn.execute(
                "UPDATE portfolio_transactions SET gross_amount=gross_amount-1 WHERE portfolio_id=%s AND transaction_type='buy'",
                (pid,),
            )
