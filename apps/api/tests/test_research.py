import os
from pathlib import Path
from uuid import uuid4

import pytest

from app.database import connect
from app.model_provider import Ollama


def library(accounts, monkeypatch):
    (other, _), (client, _) = accounts
    monkeypatch.setenv("APP_ENV", "test")
    base = "/api/v1/workspaces"
    wid = client.post(base, json={"name": "Research", "slug": uuid4().hex}).json()[
        "workspace_id"
    ]
    assert client.post(
        base + "/" + wid + "/members",
        json={
            "email": other.get("/api/v1/users/me").json()["email"],
            "role": "standard_user",
        },
    ).is_success
    q = "?workspace_id=" + wid
    path = "/api/v1/documents"
    headers = {"X-Document-Name": "sample.txt", "Content-Type": "text/plain"}
    content = b"Quarterly revenue increased to 120 million dollars."
    doc = client.post(path + q, headers=headers, content=content).json()["document_id"]
    return client, other, path, q, headers, doc


def activate(origin):
    with connect() as conn:
        provider = conn.execute(
            """INSERT INTO ai_providers(provider_key,provider_kind,display_name,base_url)
            VALUES (%s,'ollama','Test',%s) RETURNING ai_provider_id""",
            (uuid4().hex, origin),
        ).fetchone()[0]
        model = conn.execute(
            """INSERT INTO ai_models(ai_provider_id,model_key,model_name,model_type)
            VALUES (%s,'llama3.1:latest','local','chat') RETURNING ai_model_id""",
            (provider,),
        ).fetchone()[0]
        conn.execute(
            "UPDATE ai_config_versions SET is_active=false WHERE config_name='default'"
        )
        conn.execute(
            """INSERT INTO ai_config_versions(ai_model_id,version_number,config_name,generation_parameters,is_active)
        VALUES (%s,1,'default','{}',true)""",
            (model,),
        )


def test_citation_verification(accounts, monkeypatch):
    client, other, path, q, headers, doc = library(accounts, monkeypatch)
    url = "http://127.0.0.1:18999"
    monkeypatch.setenv("OLLAMA_BASE_URL", url)
    activate(url)
    monkeypatch.setattr("app.research.local_digest", lambda *args: "a" * 64)
    query = {"query": "How much was quarterly revenue?"}
    calls = []

    def respond(self, route, body, **kwargs):
        calls.append(body)
        return {"message": {"content": '{"id":0,"quote":"120 million dollars"}'}}

    monkeypatch.setattr(Ollama, "_call", respond)
    assert other.post(path + "/ask" + q, json=query).json()["status"] == "no_evidence"
    assert not calls
    result = client.post(path + "/ask" + q, json=query).json()
    assert result["citations"][0]["document_id"] == doc
    assert result["answer"] == "120 million dollars"
    citation = result["citations"][0]
    assert (
        citation["text_content"][citation["quote_start"] : citation["quote_end"]]
        == result["answer"]
    )
    monkeypatch.setattr(
        Ollama,
        "_call",
        lambda *a, **kw: {"message": {"content": '{"id":0,"quote":"invented number"}'}},
    )
    assert client.post(path + "/ask" + q, json=query).json()["status"] == "no_evidence"

    def changed(self, route, body, **kwargs):
        assert client.post(
            path + q + "&document_id=" + doc + "&expected_version=1",
            headers=headers,
            content=b"Updated figures",
        ).is_success
        return {"message": {"content": '{"id":0,"quote":"120 million dollars"}'}}

    monkeypatch.setattr(Ollama, "_call", changed)
    assert client.post(path + "/ask" + q, json=query).json()["status"] == "no_evidence"


def test_vector_profile_and_shape(monkeypatch):
    from app.research import embed, model_profile
    from fastapi import HTTPException

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:19111")
    monkeypatch.setenv("OLLAMA_EMBED_MODEL", "sample")
    model = {"name": "sample", "digest": "a" * 64}
    monkeypatch.setattr(Ollama, "_call", lambda *args, **kw: {"models": [model]})
    provider, key, first, _ = model_profile()
    model["digest"] = "b" * 64
    assert model_profile()[2] != first
    model["remote_host"] = "remote"
    with pytest.raises(HTTPException):
        model_profile()
    for rows in ([[1.0], [1.0, 2.0]], [[0], [0]], [[float("nan")], [1]], []):
        monkeypatch.setattr(Ollama, "_call", lambda *args, **kw: {"embeddings": rows})
        with pytest.raises(HTTPException):
            embed(provider, key, ["a", "b"])


@pytest.mark.skipif(
    not os.getenv("TEST_RESEARCH_ORIGIN"),
    reason="Requires isolated local Ollama and pgvector",
)
def test_real_research(accounts, monkeypatch):
    origin = os.environ["TEST_RESEARCH_ORIGIN"]
    monkeypatch.setenv("OLLAMA_BASE_URL", origin)
    monkeypatch.setenv("OLLAMA_EMBED_MODEL", "llama3.1:latest")
    with connect() as conn:
        conn.execute(
            (Path(__file__).parents[1] / "migrations/optional/vector.sql").read_text()
        )
    client, other, path, q, headers, doc = library(accounts, monkeypatch)
    activate(origin)
    index = path + "/" + doc + "/reindex" + q
    assert other.post(index).status_code == 404
    indexed = client.post(index)
    assert indexed.is_success, indexed.text
    assert indexed.json()["dimension"] == 4096
    from app.indexing import process_index_batch

    queued = client.post(index + "&background=true")
    assert queued.is_success and process_index_batch()
    assert (
        client.get(path + "/" + doc + "/index-jobs" + q).json()[0]["status"]
        == "completed"
    )
    payload = {"query": "How much was quarterly revenue?", "semantic": True}
    assert other.post(path + "/semantic-search" + q, json=payload).json() == []
    hit = client.post(path + "/semantic-search" + q, json=payload).json()[0]
    assert hit["document_id"] == doc
    hybrid = client.post(
        path + "/hybrid-search" + q,
        json={**payload, "document_id": doc, "mime_type": "text/plain"},
    )
    assert hybrid.is_success, hybrid.text
    assert hybrid.json()[0]["ranks"] == {"keyword": 1, "semantic": 1}
    assert (
        client.post(
            path + "/hybrid-search" + q, json={**payload, "mime_type": "text/csv"}
        ).json()
        == []
    )
    assert other.post(path + "/hybrid-search" + q, json=payload).json() == []
    collections = "/api/v1/research/collections" + q
    owned = client.post(collections, json=dict(name="Quarter", documents=[doc])).json()[
        "collection_id"
    ]
    empty = client.post(collections, json=dict(name="Empty", documents=[])).json()[
        "collection_id"
    ]
    assert (
        client.post(
            path + "/hybrid-search" + q, json={**payload, "collection_id": empty}
        ).json()
        == []
    )
    payload["collection_id"] = owned
    result = client.post(path + "/ask" + q, json=payload).json()
    del payload["collection_id"]
    assert result["status"] == "quoted", result
    assert "120" in result["answer"] and result["answer"] in hit["text_content"]
    assert result["citations"][0]["document_chunk_id"] == hit["document_chunk_id"]
    extra = "&document_id=" + doc + "&expected_version=1"
    assert client.post(
        path + q + extra, headers=headers, content=b"Different sample"
    ).is_success
    assert client.post(path + "/semantic-search" + q, json=payload).json() == []
    notes = [
        "North division revenue was 120 million dollars.",
        "South division revenue was 80 million dollars.",
    ]
    for n, note in enumerate(notes):
        added = client.post(
            path + q,
            headers={**headers, "X-Document-Name": f"division{n}.txt"},
            content=note.encode(),
        )
        assert added.is_success
        assert client.post(
            path + "/" + added.json()["document_id"] + "/reindex" + q
        ).is_success
    thread = client.post(
        "/api/v1/conversations" + q, json={"title": "Division comparison"}
    ).json()["conversation_id"]
    url = "/api/v1/conversations/" + thread
    response = client.post(
        url + "/messages" + q,
        json={
            "query": "What was the division revenue?",
            "mode": "model",
            "semantic": True,
        },
    )
    assert "completed" in response.text
    refs = client.get(url + q).json()["messages"][-1]["citations"]
    assert len(refs) == 2
    assert all(any(ref["quote"] in note for note in notes) for ref in refs)
    assert len({r["document"] for r in refs}) == 2
    assert other.get(url + q).status_code == 404
    print("Local Ollama and pgvector validated", indexed.json())


def test_background_job_lifecycle(accounts, monkeypatch):
    from app import indexing
    from fastapi import HTTPException

    client, other, path, q, headers, doc = library(accounts, monkeypatch)
    monkeypatch.setenv("OLLAMA_EMBED_MODEL", "fixture")
    monkeypatch.setattr(indexing, "vector_ready", lambda conn: True)

    def unavailable():
        raise HTTPException(503, "should not be stored")

    monkeypatch.setattr(indexing, "model_profile", unavailable)
    base = path + "/" + doc
    queue = base + "/reindex" + q + "&background=true"
    history = base + "/index-jobs" + q
    assert other.post(queue).status_code == 404
    job = client.post(queue).json()["job_id"]
    assert client.post(queue).json()["job_id"] == job
    assert other.get(history).json() == []
    cancel = base + "/index-jobs/" + job + "/cancel" + q
    assert other.post(cancel).status_code == 404
    assert indexing.claim()
    assert not indexing.process_index_batch()
    with connect() as conn:
        conn.execute(
            "UPDATE background_jobs SET locked_at=now()-interval '5 minutes' WHERE background_job_id=%s",
            (job,),
        )
    assert indexing.process_index_batch()
    assert client.get(history).json()[0]["status"] == "retry_wait"
    with connect() as conn:
        conn.execute(
            "UPDATE background_jobs SET available_at=now() WHERE background_job_id=%s",
            (job,),
        )
    assert indexing.process_index_batch()
    row = client.get(history).json()[0]
    assert row["status"] == "failed" and row["error"] == "provider_unavailable"
    retry = base + "/retry-processing" + q + "&job_id=" + job
    new = client.post(retry).json()["job_id"]
    assert new != job and client.post(retry).json()["job_id"] == new
    assert client.post(cancel.replace(job, new)).json()["status"] == "cancelled"
    assert client.post(queue).is_success
    assert client.post(
        path + q + "&document_id=" + doc + "&expected_version=1",
        headers=headers,
        content=b"Updated",
    ).is_success
    assert indexing.process_index_batch()
    assert client.get(history).json()[0]["error"] == "version_or_profile_changed"
    assert client.post(retry).status_code == 409
    monkeypatch.setenv("APP_ENV", "production")
    client.base_url = client.base_url.copy_with(scheme="https")
    assert client.post(queue).status_code == 403


@pytest.mark.skipif(
    not os.getenv("TEST_RESEARCH_ORIGIN") and os.getenv("TEST_PGVECTOR") != "1",
    reason="Requires isolated pgvector",
)
def test_atomic_long_document(accounts, monkeypatch):
    from app import indexing

    client, _, path, q, headers, _ = library(accounts, monkeypatch)
    with connect() as conn:
        conn.execute(
            (Path(__file__).parents[1] / "migrations/optional/vector.sql").read_text()
        )
    monkeypatch.setenv("OLLAMA_EMBED_MODEL", "fixture")
    origin = "http://127.0.0.1:11434"
    profile = ["test-" + uuid4().hex]
    monkeypatch.setattr(
        indexing, "model_profile", lambda: (None, "fixture", profile[0], origin)
    )
    monkeypatch.setattr(
        indexing, "embed", lambda p, k, rows: [[1.0, 2.0] for _ in rows]
    )
    raw = "\f".join("Quarterly sales page " + str(i) for i in range(37))
    doc = client.post(path + q, headers=headers, content=raw.encode()).json()[
        "document_id"
    ]
    base = path + "/" + doc
    url = base + "/reindex" + q

    def count():
        with connect() as conn:
            return conn.execute(
                """SELECT count(*) FROM chunk_embeddings JOIN document_chunks USING(document_chunk_id)
                JOIN document_versions USING(document_version_id) WHERE research_document_id=%s""",
                (doc,),
            ).fetchone()[0]

    def progress():
        return client.get(base + "/index-jobs" + q).json()[0]

    job = client.post(url).json()["job_id"]
    assert indexing.process_index_batch() and progress()["done"] == 4 and count() == 0
    assert client.post(base + "/index-jobs/" + job + "/cancel" + q).is_success
    assert count() == 0
    assert client.post(url).is_success
    for _ in range(9):
        assert indexing.process_index_batch() and count() == 0
    assert indexing.process_index_batch()
    assert (
        progress()["status"] == "completed"
        and progress()["done"] == 37
        and count() == 37
    )
    assert client.post(url).is_success
    assert indexing.process_index_batch() and count() == 37
    profile[0] = "changed"
    assert indexing.process_index_batch()
    assert progress()["status"] == "failed" and count() == 37
    job = client.post(url).json()["job_id"]

    def cancel_during_request(p, k, rows):
        assert client.post(base + "/index-jobs/" + job + "/cancel" + q).is_success
        return [[2.0, 3.0] for _ in rows]

    monkeypatch.setattr(indexing, "embed", cancel_during_request)
    assert indexing.process_index_batch()
    assert progress()["status"] == "cancelled" and count() == 37
    with connect() as conn:
        assert (
            conn.execute("SELECT count(*) FROM document_embedding_stage").fetchone()[0]
            == 0
        )


def test_evidence_benchmark(accounts, monkeypatch):
    client, other, path, q, headers, doc = library(accounts, monkeypatch)
    cases = [
        ("Alder", "Alder reimbursement was 74 dollars.", "reimbursement"),
        ("Birch", "Birch freight costs totaled 83 dollars.", "freight"),
        ("Maple", "Maple recorded 27 renewals.", "renewals"),
        ("Pine", "Pine warehouse capacity is 600 units.", "capacity"),
        ("Oak", "Oak issued 120 shares.", "shares"),
        ("Elm", "Elm disclosed a receivable of 27 dollars.", "receivable"),
    ]
    expected = []
    for name, text, term in cases:
        doc = client.post(
            path + q,
            headers={**headers, "X-Document-Name": name + ".txt"},
            content=("Overview 120 dollars\f" + text).encode(),
        ).json()["document_id"]
        expected.append((doc, text, term))
    hits = 0
    for doc, text, term in expected:
        ranked = client.post(
            path + "/search" + q, json={"query": term, "mime_type": "text/plain"}
        ).json()
        row = ranked[0]
        hits += int(
            row["document_id"] == doc
            and row["page_number"] == 2
            and row["text_content"] == text
        )
        link = path + "/" + doc + "/chunks/" + row["document_chunk_id"] + q
        assert client.get(link).json()["text_content"] == text
        assert other.get(link).status_code == 404
        assert (
            client.post(
                path + "/search" + q, json={"query": term, "mime_type": "text/csv"}
            ).json()
            == []
        )
        assert (
            len(
                client.post(
                    path + "/search" + q, json={"query": "Overview", "document_id": doc}
                ).json()
            )
            == 1
        )
    assert hits == len(cases)
    print(f"Keyword exact evidence at rank one {hits}/{len(cases)}")
    for term in ("absentmetric", "nonexistentbond"):
        assert client.post(path + "/search" + q, json={"query": term}).json() == []
    assert client.post(
        path + q + "&document_id=" + doc + "&expected_version=1",
        headers=headers,
        content=b"Updated",
    ).is_success
    assert client.get(link).status_code == 404


def test_fusion_keeps_complementary_evidence():
    from app.research import fuse

    def row(doc, n):
        return {"document_id": doc, "document_chunk_id": n}

    a, b, c = row(1, 1), row(1, 2), row(2, 3)
    results = fuse([a, b], [c, b])
    assert [r["document_chunk_id"] for r in results] == [2, 1, 3]
    assert results[0]["ranks"] == {"keyword": 2, "semantic": 2}
    assert len(fuse([a, b], [c, b], True)) == 2


def test_exact_quote_boundaries():
    from app.research import complete_quote

    text = "North margin fell −12.5% and net sales reached 1,200 dollars."
    for fragment in ("12.5%", "−12", "−12.5", "200 dollars", "1", "argin", "", None):
        assert not complete_quote(text, fragment)
    assert complete_quote(text, "−12.5%")
    assert complete_quote(text, "1,200 dollars")
    assert not complete_quote("Sales 10 and costs 10", "10")


@pytest.mark.skipif(
    not os.getenv("TEST_RESEARCH_ORIGIN"), reason="Requires private Ollama and pgvector"
)
def test_long_document_hybrid_benchmark(accounts, monkeypatch):
    from app.indexing import process_index_batch

    client, other, path, q, headers, _ = library(accounts, monkeypatch)
    with connect() as conn:
        conn.execute(
            (Path(__file__).parents[1] / "migrations/optional/vector.sql").read_text()
        )
    monkeypatch.setenv("OLLAMA_BASE_URL", os.environ["TEST_RESEARCH_ORIGIN"])
    monkeypatch.setenv("OLLAMA_EMBED_MODEL", "llama3.1:latest")
    cases = {
        2: ("freight", "Alder freight expenses reached 27 million."),
        17: ("warehouse", "Birch warehouse capacity was 54 units."),
        26: ("royalties", "Royalty income from royalties rose 6 percent."),
        35: ("dividends", "Maple paid dividends of 27 million."),
    }
    pages = [
        cases[i][1]
        if i in cases
        else f"Note {i} on projected quarterly sales of 27 million."
        for i in range(1, 36)
    ]
    doc = client.post(
        path + q, headers=headers, content="\f".join(pages).encode()
    ).json()["document_id"]
    base = path + "/" + doc
    queued = client.post(base + "/reindex" + q)
    assert queued.json()["status"] == "queued"
    for _ in range(9):
        assert process_index_batch()
    progress = client.get(base + "/index-jobs" + q).json()[0]
    assert progress["status"] == "completed" and progress["done"] == 35, progress
    ranks = []
    for page, (term, evidence) in cases.items():
        result = client.post(
            path + "/hybrid-search" + q, json={"query": term, "document_id": doc}
        )
        assert result.is_success, result.text
        ranked = result.json()
        assert all(r["document_id"] == doc for r in ranked)
        ranks.append(
            next(
                (
                    i
                    for i, r in enumerate(ranked, 1)
                    if r["page_number"] == page and r["text_content"] == evidence
                ),
                0,
            )
        )
    print(
        "Hybrid known page ranks",
        ranks,
        "Recall@5",
        sum(bool(r) for r in ranks) / len(ranks),
        "MRR@5",
        round(sum(1 / r for r in ranks if r) / len(ranks), 3),
    )
    assert all(1 <= r <= 5 for r in ranks), ranks
    assert other.get(base + "/index-jobs" + q).json() == []


@pytest.mark.skipif(
    not os.getenv("TEST_RESEARCH_ORIGIN") and os.getenv("TEST_PGVECTOR") != "1",
    reason="Requires isolated pgvector",
)
def test_private_vector_search_and_replacement(accounts, monkeypatch):
    from app import research

    client, other, path, query, headers, doc = library(accounts, monkeypatch)
    with connect() as conn:
        conn.execute(
            (Path(__file__).parents[1] / "migrations/optional/vector.sql").read_text()
        )
    profile = "fixture-" + uuid4().hex
    monkeypatch.setattr(
        research,
        "model_profile",
        lambda: (None, "fixture", profile, "http://127.0.0.1:11434"),
    )
    monkeypatch.setattr(
        research, "embed", lambda provider, key, rows: [[1.0, 2.0] for _ in rows]
    )
    index = path + "/" + doc + "/reindex" + query
    assert other.post(index).status_code == 404
    assert client.post(index).json()["dimension"] == 2
    payload = {"query": "revenue", "document_id": doc, "semantic": True}
    search = path + "/hybrid-search" + query
    (hit,) = client.post(search, json=payload).json()
    assert hit["document_id"] == doc
    assert hit["ranks"] == {"keyword": 1, "semantic": 1}
    assert other.post(search, json=payload).json() == []
    assert client.post(
        path + query + "&document_id=" + doc + "&expected_version=1",
        headers=headers,
        content=b"Updated outlook",
    ).is_success
    assert client.post(search, json=payload).json() == []
