from uuid import uuid4

from app.documents import chunks


def test_character_offsets_and_pages():
    text = "Résumé " + ("sample " * 400) + "\f\fFinal note"
    results = list(chunks(text))
    assert len(results) > 3 and results[-1][2] == 3
    for i, part, page, start, end, digest in results:
        assert part == text[start:end]
        assert len(part) <= 1200 and len(digest) == 64


def test_private_text_search_and_preview(accounts, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    (other, oid), (user, _) = accounts
    ws = "/api/v1/workspaces"
    wid = user.post(ws, json={"name": "Documents", "slug": uuid4().hex}).json()[
        "workspace_id"
    ]
    target = {
        "email": other.get("/api/v1/users/me").json()["email"],
        "role": "standard_user",
    }
    members = ws + "/" + wid + "/members"
    assert user.post(members, json=target).is_success
    path = "/api/v1/documents"
    query = "?workspace_id=" + wid
    headers = {"X-Document-Name": "Synthetic%20notes.txt", "Content-Type": "text/plain"}
    raw = b"First section\fSecond quarter revenue rose."

    def upload(data, client=user):
        return client.post(path + query, content=data, headers=headers)

    for bad in (b"", b" ", b"x\x00y", b"\xff"):
        assert upload(bad).status_code == 422
    monkeypatch.setenv("DOCUMENT_MAX_BYTES", "3")
    assert upload(raw).status_code == 413
    monkeypatch.setenv("DOCUMENT_MAX_BYTES", "1024")
    result = upload(raw).json()
    doc = result["document_id"]
    assert not result["duplicate"]
    assert (
        user.get(path + "/" + doc + "/versions" + query).json()[0]["version_number"]
        == 1
    )
    assert upload(raw).json() == {"document_id": doc, "duplicate": True}
    assert len(user.get(path + query).json()) == 1
    assert user.get(path + "/" + doc + query).json()["title"] == "Synthetic notes.txt"
    search = path + "/search" + query
    payload = {"query": "revenue quarter"}
    hit = user.post(search, json=payload).json()[0]
    assert (
        hit["page_number"] == 2
        and hit["text_content"] == "Second quarter revenue rose."
    )
    preview = path + "/" + doc + "/chunks" + query
    assert user.get(preview).json()[1] == hit
    assert other.get(preview).status_code == 404
    assert other.get(path + "/" + doc + query).status_code == 404
    assert other.post(search, json=payload).json() == []
    assert user.post(search, json={"query": "unrelated"}).json() == []
    assert upload(raw, other).json()["document_id"] != doc
    assert user.delete(members + "/" + str(oid)).status_code == 204
    assert other.post(search, json=payload).status_code == 403
    monkeypatch.setenv("APP_ENV", "production")
    user.base_url = user.base_url.copy_with(scheme="https")
    assert not user.get(path + "/capabilities" + query).json()["upload_enabled"]
    assert upload(raw).status_code == 403


def sample_pdf():
    objects = [
        b"<</Type /Catalog /Pages 2 0 R>>",
        b"<</Type /Pages /Count 2 /Kids [3 0 R 4 0 R]>>",
    ]
    for n in [6, 7]:
        objects.append(
            f"<</Type /Page /Parent 2 0 R /MediaBox [0 0 400 400] /Resources <</Font <</F1 5 0 R>>>> /Contents {n} 0 R>>".encode()
        )
    objects.append(b"<</Type /Font /Subtype /Type1 /BaseFont /Helvetica>>")
    for label in ["First page", "Operating margin"]:
        stream = f"BT /F1 12 Tf 50 300 Td ({label}) Tj ET".encode()
        objects.append(
            f"<</Length {len(stream)}>>\nstream\n".encode() + stream + b"\nendstream"
        )
    raw = b"%PDF-1.4\n"
    entries = []
    for n, obj in enumerate(objects, 1):
        entries.append(f"{len(raw):010d} 00000 n \n")
        raw += f"{n} 0 obj\n".encode() + obj + b"\nendobj\n"
    return (
        raw
        + (
            "xref\n0 8\n0000000000 65535 f \n"
            + "".join(entries)
            + f"trailer\n<</Size 8 /Root 1 0 R>>\nstartxref\n{len(raw)}\n%%EOF\n"
        ).encode()
    )


def test_version_history_and_csv(accounts):
    (other, _), (client, _) = accounts
    ws = "/api/v1/workspaces"
    wid = client.post(ws, json={"name": "Test", "slug": uuid4().hex}).json()[
        "workspace_id"
    ]
    q = "?workspace_id=" + wid
    path = "/api/v1/documents"

    def upload(name, mime, raw, extra=""):
        return client.post(
            path + q + extra,
            content=raw,
            headers={"Content-Type": mime, "X-Document-Name": name},
        )

    assert upload("x.csv", "text/csv", b"A,B\n1").status_code == 422
    assert upload("x.pdf", "application/pdf", b"not pdf").status_code == 422
    doc = upload("one.csv", "text/csv", b"name,earnings\nalder,120\nbirch,140").json()[
        "document_id"
    ]
    base = path + "/" + doc
    extra = "&document_id=" + doc + "&expected_version=1"
    assert upload("wrong.txt", "text/plain", b"\0", extra).status_code == 422
    assert client.get(base + q).json()["version_number"] == 1
    assert upload("one.md", "text/markdown", b"new research", extra).is_success
    assert upload("one.md", "text/markdown", b"other", extra).status_code == 409
    assert upload("one.md", "text/markdown", b"new research", extra).json()["duplicate"]
    assert client.patch(base + q, json={"title": "Analysis"}).is_success
    assert client.get(base + q).json()["title"] == "Analysis"
    versions = client.get(base + "/versions" + q).json()
    assert [v["is_active"] for v in versions] == [True, False]
    assert client.post(path + "/search" + q, json={"query": "earnings"}).json() == []
    old = client.get(base + "/chunks" + q + "&version=1").json()
    assert old[1]["text_content"] == "name: birch | earnings: 140"
    assert other.get(base + "/chunks" + q + "&version=1").status_code == 403
    assert client.get(base + "/chunks" + q).json()[0]["text_content"] == "new research"


def test_pdf_source_pages(accounts):
    from app.extract import pdf_command

    if not pdf_command():
        import pytest

        pytest.skip("Isolated PDF parser not installed")
    (_, _), (client, _) = accounts
    ws = "/api/v1/workspaces"
    wid = client.post(ws, json={"name": "PDF", "slug": uuid4().hex}).json()[
        "workspace_id"
    ]
    q = "?workspace_id=" + wid
    path = "/api/v1/documents"
    result = client.post(
        path + q,
        content=sample_pdf(),
        headers={"Content-Type": "application/pdf", "X-Document-Name": "example.pdf"},
    )
    assert result.is_success
    rows = client.post(path + "/search" + q, json={"query": "margin"}).json()
    assert rows[0]["page_number"] == 2 and "Operating margin" in rows[0]["text_content"]


def test_maximum_pages_last_excerpt(accounts, monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    (_, _), (user, _) = accounts
    workspace = user.post(
        "/api/v1/workspaces", json={"name": "Wide", "slug": uuid4().hex}
    ).json()["workspace_id"]
    path = "/api/v1/documents"
    suffix = "?workspace_id=" + workspace
    headers = {"X-Document-Name": "long.txt", "Content-Type": "text/plain"}
    raw = b"Quarter\f" * 1023 + b"Lastmarker"
    accepted = user.post(path + suffix, headers=headers, content=raw)
    assert accepted.is_success
    match = user.post(path + "/search" + suffix, json={"query": "Lastmarker"}).json()[0]
    assert match["page_number"] == 1024 and match["chunk_index"] == 1023
    assert (
        user.post(
            path + suffix, headers=headers, content=raw + b"\fOverflow"
        ).status_code
        == 422
    )
