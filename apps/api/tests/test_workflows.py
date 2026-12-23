from uuid import uuid4
from app.alerts import process_due_screen
from app.database import connect
from app.demo_market import ingest


def test_watchlist_digest(accounts, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    ingest()
    (peer, _), (user, _) = accounts
    w = user.post(
        "/api/v1/workspaces", json={"name": "Digest", "slug": uuid4().hex}
    ).json()["workspace_id"]
    assert user.post(
        "/api/v1/workspaces/" + w + "/members",
        json={
            "email": peer.get("/api/v1/users/me").json()["email"],
            "role": "standard_user",
        },
    ).is_success

    def url(path):
        return "/api/v1/" + path + "?workspace_id=" + w

    rule = dict(
        name="All priced",
        logic="all",
        conditions=[dict(metric="close", op="gte", value=1)],
    )
    saved = user.post(url("screens"), json=rule).json()
    lid = user.post(url("watchlists"), json={"name": "Desk"}).json()["watchlist_id"]
    config = {**saved, "minutes": 15, "watchlist_id": lid, "name": "Morning"}
    api = url("workflows")
    assert user.post(api, json=config).status_code == 422
    items = url("watchlists/" + lid + "/items")
    prices = {
        x["symbol"]: x["instrument_id"] for x in user.get(url("instruments")).json()
    }
    assert user.post(items, json={"instrument_id": prices["DEMOB"]}).is_success
    assert peer.post(api, json=config).status_code == 404
    response = user.post(api, json=config)
    assert response.status_code == 201, response.text
    wid = response.json()["workflow_id"]
    assert user.post(api, json=config).status_code == 409
    assert len(user.get(api).json()) == 1
    assert peer.get(api).json() == []
    path = url("workflows/" + wid + "/runs")
    req = {"reference": str(uuid4())}
    assert peer.post(path, json=req).status_code == 404
    assert peer.get(path).status_code == 404
    first = user.post(path, json=req)
    assert first.is_success, first.text
    assert user.post(path, json=req).json() == first.json()
    result = user.get(path).json()
    assert len(result) == 1 and result[0]["result"]["symbols"] == ["DEMOB"]
    assert result[0]["result"]["matches"][0]["symbol"] == "DEMOB"
    assert len(user.get(url("notifications")).json()) == 1
    assert len(user.get(url("signals")).json()) == 1
    assert user.post(items, json={"instrument_id": prices["DEMOA"]}).is_success

    def due():
        with connect() as conn:
            conn.execute(
                "UPDATE workflow_schedules SET next_run_at=now() WHERE workflow_definition_id=%s",
                (wid,),
            )
        assert process_due_screen()

    due()
    history = user.get(path).json()
    assert len(history) == 2 and history[0]["scheduled"]
    assert history[0]["result"]["symbols"] == ["DEMOA", "DEMOB"]
    assert history[1] == result[0]
    assert len(user.get(url("notifications")).json()) == 2
    assert user.delete(url("watchlists/" + lid)).is_success
    due()
    assert user.get(path).json()[0]["status"] == "failed"
    assert user.get(api).json()[0]["schedule_status"] == "paused"
    assert len(user.get(url("screen-runs")).json()) == 2
    assert user.get(url("alerts")).json()[0]["stale"]
    retry = {"reference": str(uuid4())}
    failed = user.post(path, json=retry).json()
    assert failed["status"] == "failed"
    assert user.post(path, json=retry).json() == failed
    with connect() as conn:
        assert (
            conn.execute(
                "SELECT outcome FROM audit_events WHERE resource_id=%s",
                (failed["workflow_run_id"],),
            ).fetchone()[0]
            == "failure"
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM workflow_steps JOIN workflow_versions USING(workflow_version_id) WHERE workflow_definition_id=%s",
                (wid,),
            ).fetchone()[0]
            == 3
        )


def test_preview_publish_restore_and_monitor(accounts, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    ingest()
    (peer, _), (user, _) = accounts
    w = user.post(
        "/api/v1/workspaces", json={"name": "Versions", "slug": uuid4().hex}
    ).json()["workspace_id"]
    assert user.post(
        "/api/v1/workspaces/" + w + "/members",
        json={
            "email": peer.get("/api/v1/users/me").json()["email"],
            "role": "standard_user",
        },
    ).is_success

    def url(path):
        return "/api/v1/" + path + "?workspace_id=" + w

    lid = user.post(url("watchlists"), json={"name": "Research"}).json()["watchlist_id"]
    iid = user.get(url("instruments") + "&q=DEMOA").json()[0]["instrument_id"]
    assert user.post(
        url("watchlists/" + lid + "/items"), json={"instrument_id": iid}
    ).is_success

    def sources(value):
        screen = user.post(
            url("screens"),
            json=dict(
                name=str(value),
                logic="all",
                conditions=[dict(metric="close", op="gte", value=value)],
            ),
        ).json()
        return dict(**screen, watchlist_id=lid)

    first, second = sources(100), sources(200)
    preview = url("workflows/preview")
    assert peer.post(preview, json=first).status_code == 404
    assert user.post(preview, json={**first, "version": 2}).status_code == 404
    assert user.post(preview, json=first).json()["matches"][0]["symbol"] == "DEMOA"
    assert user.post(preview, json=second).json()["matches"] == []
    for name in ("screen-runs", "signals", "notifications", "workflows"):
        assert user.get(url(name)).json() == []
    wid = user.post(
        url("workflows"), json=dict(**first, name="Desk", minutes=60)
    ).json()["workflow_id"]
    versions = url("workflows/" + wid + "/versions")
    runs = url("workflows/" + wid + "/runs")
    original = user.get(url("workflows")).json()[0]
    initial = user.get(versions).json()[0]
    assert initial["available"]
    assert peer.get(versions).status_code == 404
    assert user.post(runs, json=dict(reference=str(uuid4()))).is_success
    change = dict(**second, expected_version_id=initial["workflow_version_id"])
    assert peer.post(versions, json=change).status_code == 404
    updated = user.post(versions, json=change).json()
    assert updated["version_number"] == 2
    assert user.post(versions, json=change).status_code == 409
    assert (
        user.get(url("workflows")).json()[0]["next_run_at"] == original["next_run_at"]
    )
    with connect() as conn:
        conn.execute(
            "UPDATE workflow_schedules SET next_run_at=now() WHERE workflow_definition_id=%s",
            (wid,),
        )
    assert process_due_screen()
    rows = user.get(runs).json()
    assert [r["version_number"] for r in rows] == [2, 1]
    assert rows[0]["scheduled"] and rows[0]["result"]["matches"] == []
    assert rows[1]["result"]["matches"] and float(rows[1]["duration_ms"]) >= 0
    schedule = url("workflows/" + wid + "/schedules")
    assert user.post(schedule, json={"enabled": False, "minutes": 60}).is_success
    restored = user.post(
        versions, json=dict(**first, expected_version_id=updated["workflow_version_id"])
    ).json()
    assert restored["version_number"] == 3
    history = user.get(versions).json()
    assert history[0]["rule"] == history[2]["rule"] and history[2] == initial
    assert user.post(runs, json=dict(reference=str(uuid4()))).status_code == 409
    assert user.get(runs).json() == rows
