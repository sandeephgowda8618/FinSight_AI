import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest

from app import conversations


@pytest.fixture
def library(accounts):
    (peer, _), (user, _) = accounts
    url = "/api/v1/workspaces"
    w = user.post(url, json={"name": "Personal", "slug": uuid4().hex}).json()[
        "workspace_id"
    ]
    assert user.post(
        url + "/" + w + "/members",
        json={
            "email": peer.get("/api/v1/users/me").json()["email"],
            "role": "standard_user",
        },
    ).is_success
    suffix = "?workspace_id=" + w
    files = []
    for name, content in [
        ("Overview", "Quarterly revenue rose.\f" * 10),
        ("Details", "Quarterly revenue reached 120 million."),
    ]:
        files.append(
            user.post(
                "/api/v1/documents" + suffix,
                content=content.encode(),
                headers={
                    "Content-Type": "text/plain",
                    "X-Document-Name": name + ".txt",
                },
            ).json()["document_id"]
        )
    root = "/api/v1/conversations"
    c = user.post(root + suffix, json={"title": "Test research"}).json()[
        "conversation_id"
    ]
    return user, peer, suffix, root + "/" + c, files


def test_thread_sources_and_reports(library):
    user, peer, q, path, files = library
    assert peer.get(path + q).status_code == 404
    assert peer.get("/api/v1/conversations" + q).json() == []
    assert peer.delete(path + q).status_code == 404
    assert user.patch(path + q, json={"title": "Results"}).is_success
    body = {"query": "quarterly revenue"}
    assert peer.post(path + "/messages" + q, json=body).status_code == 404
    stream = user.post(path + "/messages" + q, json=body)
    events = [json.loads(line) for line in stream.iter_lines()]
    assert [e["event"] for e in events] == [
        "started",
        "citation",
        "citation",
        "completed",
    ]
    detail = user.get(path + q).json()
    assert detail["title"] == "Results"
    answer = detail["messages"][-1]
    assert {c["document"] for c in answer["citations"]} == set(files)
    feedback = {"message_id": answer["message_id"], "rating": "helpful"}
    assert peer.post("/api/v1/analysis/feedback" + q, json=feedback).status_code == 404
    assert user.post("/api/v1/analysis/feedback" + q, json=feedback).is_success
    assert user.get(path + q).json()["messages"][-1]["rating"] == "helpful"
    retry = path + "/messages/" + answer["message_id"] + "/regenerate"
    assert user.post(retry + q).is_success
    assert user.get(path + q).json()["messages"][-1]["generation_number"] == 2
    reports = "/api/v1/reports"
    spec = {"title": "Results summary", "conversation_id": path.split("/")[-1]}
    assert peer.post(reports + q, json=spec).status_code == 404
    report = reports + "/" + user.post(reports + q, json=spec).json()["report_id"]
    assert len(user.get(report + q).json()["sections"]) == 1
    assert peer.get(report + q).status_code == 404
    assert peer.post(report + "/exports" + q).status_code == 404
    assert "120 million" in user.post(report + "/exports" + q).text
    assert user.post(
        "/api/v1/documents" + q + "&document_id=" + files[1] + "&expected_version=1",
        headers={"Content-Type": "text/plain", "X-Document-Name": "New.txt"},
        content=b"Replacement",
    ).is_success
    assert "120 million" not in user.get(path + q).text
    assert "120 million" not in user.get(report + q).text
    assert "Source changed" in user.post(report + "/exports" + q).text
    assert user.delete(path + q).status_code == 204
    assert user.get(path + q).status_code == 404
    assert user.get(report + q).is_success


def test_stop_and_failure(library, monkeypatch):
    user, peer, q, path, _ = library
    entered = Event()
    release = Event()
    real = conversations.retrieve

    def pending(*args):
        entered.set()
        assert release.wait(10)
        return real(*args)

    monkeypatch.setattr(conversations, "retrieve", pending)
    send = path + "/messages" + q
    with ThreadPoolExecutor() as executor:
        task = executor.submit(user.post, send, json={"query": "revenue"})
        try:
            assert entered.wait(5)
            assert user.post(send, json={"query": "another"}).status_code == 409
            assert peer.post(path + "/generation/stop" + q).status_code == 404
            assert user.post(path + "/generation/stop" + q).is_success
        finally:
            release.set()
        assert "citation" not in task.result().text
    assert user.get(path + q).json()["messages"][-1]["status"] == "cancelled"

    def broken(*args):
        raise RuntimeError("private fault")

    monkeypatch.setattr(conversations, "retrieve", broken)
    failed = user.post(send, json={"query": "revenue"})
    assert "failed" in failed.text and "private fault" not in failed.text
    monkeypatch.setattr(conversations, "retrieve", real)
    assert "completed" in user.post(send, json={"query": "unrelated"}).text
    assert user.get(path + q).json()["messages"][-1]["citations"] == []


def test_collection_filters_and_feedback(library, monkeypatch):
    user, peer, q, path, files = library
    root = "/api/v1/research/collections"
    docs = "/api/v1/documents"
    meta = dict(
        title="Results",
        publisher="Example",
        tags=["Revenue", "revenue"],
        document_type="filing",
    )
    assert user.patch(docs + "/" + files[1] + q, json=meta).is_success
    assert user.get(docs + "/" + files[1] + q).json()["tags"] == ["revenue"]
    spec = dict(name="Reports", description="", documents=[files[1]])
    assert peer.post(root + q, json=spec).status_code == 404
    cid = user.post(root + q, json=spec).json()["collection_id"]
    assert peer.get(root + q).json() == []
    assert user.post(root + q, json=spec).status_code == 409
    scoped = dict(query="revenue", collection_id=cid, tag="REVENUE")
    results = user.post(docs + "/search" + q, json=scoped).json()
    assert len(results) == 1 and results[0]["document_id"] == files[1]
    assert user.post(docs + "/search" + q, json={**scoped, "tag": "other"}).json() == []
    assert (
        user.post(
            path + "/messages" + q, json={**scoped, "collection_id": str(uuid4())}
        ).status_code
        == 404
    )
    assert "120 million" in user.post(path + "/messages" + q, json=scoped).text
    answer = user.get(path + q).json()["messages"][-1]
    assert len(answer["citations"]) == 1
    feedback = dict(
        message_id=answer["message_id"], rating="report_issue", comment="Verify date"
    )
    assert user.post("/api/v1/analysis/feedback" + q, json=feedback).is_success
    assert user.get(path + q).json()["messages"][-1]["comment"] == "Verify date"
    edit = dict(
        name="Reports",
        documents=[],
        updated_at=user.get(root + q).json()[0]["updated_at"],
    )
    assert user.patch(root + "/" + cid + q, json=edit).is_success
    assert user.patch(root + "/" + cid + q, json=edit).status_code == 409
    assert user.post(
        path + "/messages/" + answer["message_id"] + "/regenerate" + q
    ).is_success
    assert user.get(path + q).json()["messages"][-1]["citations"] == []

    def unavailable(*args):
        raise RuntimeError("offline")

    monkeypatch.setattr(conversations, "chat_model", unavailable)
    assert (
        "failed"
        in user.post(
            path + "/messages" + q, json=dict(query="revenue", mode="model")
        ).text
    )
    assert (
        "120 million"
        in user.post(path + "/messages" + q, json=dict(query="revenue")).text
    )


def test_calculation_replay_and_report(library, monkeypatch):
    from app.demo_market import ingest
    from app.database import connect
    from decimal import Decimal

    monkeypatch.setenv("APP_ENV", "test")
    snapshot = ingest()
    user, peer, q, path, _ = library
    cid = path.split("/")[-1]
    root = "/api/v1/analysis/tools"
    assert len(user.get(root + q).json()) == 2
    body = dict(
        conversation_id=cid,
        reference=str(uuid4()),
        start="2026-01-05",
        end="2026-01-06",
        symbol="DEMOA",
    )
    url = root + "/price-return/execute" + q
    assert peer.post(url, json=body).status_code == 404
    assert user.post(root + "/shell/execute" + q, json=body).status_code == 404
    assert user.post(url, json={**body, "end": "2026-01-05"}).status_code == 422
    result = user.post(url, json=body).json()
    assert Decimal(result["value"]) == Decimal("5.25") and result["snapshot_id"] == str(
        snapshot
    )
    assert user.post(url, json=body).json() == result
    assert user.post(url, json={**body, "symbol": "DEMOB"}).status_code == 409
    rows = user.get(path + q).json()["messages"]
    assert len(rows) == 2 and rows[-1]["calculation"] == result
    assert (
        user.post(
            path + "/messages/" + rows[-1]["message_id"] + "/regenerate" + q
        ).status_code
        == 409
    )
    other = root + "/close-range/execute" + q
    assert (
        user.post(other, json={**body, "reference": str(uuid4())}).json()["unit"]
        == "USD"
    )
    assert user.post(
        path + "/messages" + q, json={"query": "quarterly revenue"}
    ).is_success
    answer = user.get(path + q).json()["messages"][-1]
    pair = {
        **body,
        "reference": str(uuid4()),
        "evidence_message_id": answer["message_id"],
    }
    assert (
        user.post(url, json={**pair, "evidence_message_id": str(uuid4())}).status_code
        == 404
    )
    assert user.post(url, json=pair).json()["template"] == "evidence-comparison-v1"
    assert user.get(path + q).json()["messages"][-1]["citations"] == answer["citations"]
    reports = "/api/v1/reports"
    rid = user.post(
        reports + q, json=dict(title="Calculations", conversation_id=cid)
    ).json()["report_id"]
    download = reports + "/" + rid + "/exports" + q
    assert str(snapshot) in user.post(download).text
    assert peer.post(download).status_code == 404
    w = q.split("=")[1]
    with connect() as conn:
        conn.execute(
            "INSERT INTO workspace_tool_policies(workspace_id,tool_registry_id) SELECT %s,tool_registry_id FROM tool_registry WHERE tool_key='price-return'",
            (w,),
        )
    assert len(user.get(root + q).json()) == 1
    assert user.post(url, json=body).status_code == 404
    with connect() as conn:
        conn.execute(
            "UPDATE workspace_members SET member_status='removed' WHERE workspace_id=%s",
            (w,),
        )
    assert user.get(path + q).status_code == 403
    assert user.post(download).status_code == 403


def test_rendered_reports_and_receipts(library):
    import csv
    from hashlib import sha256
    from io import StringIO

    user, peer, q, path, files = library
    assert user.post(path + "/messages" + q, json={"query": "revenue"}).is_success
    root = "/api/v1/reports"
    body = dict(title="=1+2<script>bad()</script>", conversation_id=path.split("/")[-1])
    rid = user.post(root + q, json=body).json()["report_id"]
    report = root + "/" + rid

    def export(fmt):
        return user.post(report + "/exports" + q + "&format=" + fmt)

    assert export("unknown").status_code == 422
    html = export("html")
    assert "<script>" not in html.text and "&lt;script&gt;" in html.text
    assert html.content == export("html").content
    receipt = report + "/exports/" + html.headers["x-export-id"] + q
    assert peer.get(receipt).status_code == 404
    assert user.get(receipt).json()["sha256"] == sha256(html.content).hexdigest()
    table = list(csv.DictReader(StringIO(export("csv").text)))
    assert table[1]["value"] == "'" + body["title"]
    assert export("json").json() == user.get(report + q).json()
    assert user.post(
        "/api/v1/documents" + q + "&document_id=" + files[1] + "&expected_version=1",
        headers={"Content-Type": "text/plain", "X-Document-Name": "v2.txt"},
        content=b"Different",
    ).is_success
    for fmt in ("txt", "csv", "html", "json"):
        assert "120 million" not in export(fmt).text
    assert peer.patch(report + "/archive" + q).status_code == 404
    assert user.patch(report + "/archive" + q).status_code == 204
    assert user.get(root + q).json() == []
    assert export("json").status_code == 404
