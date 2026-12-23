import csv
from dataclasses import replace
from decimal import Decimal
from io import StringIO
from uuid import uuid4
import pytest
from app.demo_market import FixtureProvider, ingest, validate
from app.database import connect


def test_feed_validation():
    rows = FixtureProvider().fetch()
    assert validate(rows[::-1]) == rows
    for invalid in ([None], rows[:-1], rows + [rows[0]]):
        with pytest.raises(ValueError):
            validate(invalid)
    for changes in (
        dict(currency="EUR"),
        dict(symbol="FOREIGN"),
        dict(low=0),
        dict(high=1),
        dict(volume=-1),
        dict(timestamp=rows[0].timestamp.replace(hour=20)),
        dict(close=1.5),
        dict(basis="adjusted"),
    ):
        with pytest.raises(ValueError):
            validate([replace(rows[0], **changes), *rows[1:]])


def test_lineage_failure_recovery_export(accounts, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    sid = ingest()
    (admin, _), (peer, _) = accounts
    w = admin.post(
        "/api/v1/workspaces", json={"name": "Market", "slug": uuid4().hex}
    ).json()["workspace_id"]

    def url(route):
        return "/api/v1/" + route + "?workspace_id=" + w

    overview = url("market/overview")
    runs = "market-data/ingestion-runs"
    assert peer.get(overview).status_code == 403
    assert peer.post(url(runs), json={"reference": str(uuid4())}).status_code == 403
    result = admin.get(overview).json()
    assert result["snapshot"]["data_snapshot_id"] == str(sid)
    assert [x["symbol"] for x in result["items"]] == ["DEMOA", "DEMOB", "DEMOC"]
    assert result["items"][2]["price"] is None
    assert Decimal(result["items"][1]["volume"]) == 0
    assert (
        admin.get(url("market-data/providers")).json()[0]["data_delay_type"] == "demo"
    )
    assert (
        admin.get(url("market-data/source-registry")).json()[0]["licence_status"]
        == "research_only"
    )
    args = {"reference": str(uuid4())}
    response = admin.post(url(runs), json=args)
    assert response.is_success, response.text
    assert admin.post(url(runs), json=args).json() == response.json()
    run = runs + "/" + response.json()["run_id"]
    assert admin.get(url(run)).json()["raw_count"] == 180
    assert admin.post(url(run + "/reconcile")).json()["verified"]
    with connect() as conn:
        conn.execute(
            "UPDATE raw_data_records SET payload_hash=repeat('0',64) WHERE ingestion_batch_id=%s AND external_record_key='DEMOA-2026-01-06'",
            (response.json()["run_id"],),
        )
    mismatch = admin.post(url(run + "/reconcile")).json()
    assert (
        mismatch["bars_verified"]
        and not mismatch["raw_verified"]
        and not mismatch["verified"]
    )
    iid = result["items"][0]["instrument_id"]
    bars = url("instruments/" + iid + "/bars")
    pinned = (
        bars + "&snapshot_id=" + str(sid) + "&start=2026-01-05&end=2026-01-06&period=5"
    )
    assert peer.get(pinned + "&format=csv").status_code == 403
    assert admin.get(bars + "&format=csv").status_code == 422
    assert admin.get(overview + "&snapshot_id=" + str(uuid4())).status_code == 404
    original = admin.get(pinned).json()
    assert len(original) == 2 and original[0]["indicators"]["sma"]

    def download():
        file = admin.get(pinned + "&format=csv")
        assert file.headers["content-disposition"].endswith(
            'DEMOA-2026-01-05-2026-01-06.csv"'
        )
        rows = list(csv.DictReader(StringIO(file.text)))
        assert len(rows) == len(original)
        for row, bar in zip(rows, original, strict=True):
            assert row["close_price"] == bar["close_price"]
            assert row["sma"] == bar["indicators"]["sma"]
            assert row["data_snapshot_id"] == str(sid)
        return file.content

    file = download()

    class Offline:
        def fetch(self):
            raise OSError("private provider failure")

    class Revised:
        def fetch(self):
            rows = FixtureProvider().fetch()
            rows[89] = replace(rows[89], close=10530)
            return rows

    class Gap:
        def fetch(self):
            return FixtureProvider().fetch()[1:]

    for provider, code in [
        (Offline(), "provider_unavailable"),
        (Gap(), "missing_observation"),
    ]:
        with pytest.raises(RuntimeError, match=code):
            ingest(provider)
        assert admin.get(url(runs)).json()[0]["error_summary"] == code
        assert admin.get(url("data-quality/issues")).json()[0]["issue_code"] == code
        assert admin.get(overview).json()["snapshot"]["provider_status"] == "degraded"
        assert download() == file
    try:
        revision = ingest(Revised())
        assert revision != sid
        info = admin.get(overview).json()
        assert info["snapshot"]["parent_snapshot_id"] == str(sid)
        assert Decimal(info["items"][0]["price"]) == Decimal("105.30")
        assert download() == file
        assert (
            admin.get(overview + "&snapshot_id=" + str(sid)).json()["snapshot"][
                "snapshot_status"
            ]
            == "superseded"
        )
    finally:
        assert ingest() == sid
    assert admin.get(overview).json()["snapshot"]["provider_status"] == "healthy"
    with connect() as conn:
        conn.execute(
            "UPDATE source_registry SET enabled=false WHERE source_key='finsight.demo.v1'"
        )
    try:
        assert admin.get(overview).json()["status"] == "unavailable"
        assert admin.get(pinned + "&format=csv").status_code == 404
        assert admin.get(url(runs)).status_code == 404
    finally:
        with connect() as conn:
            conn.execute(
                "UPDATE source_registry SET enabled=true WHERE source_key='finsight.demo.v1'"
            )
