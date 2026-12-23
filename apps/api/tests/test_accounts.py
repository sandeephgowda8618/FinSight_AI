from email import message_from_bytes
from email.policy import default
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app.auth import token_digest, verify_password
from app.database import connect
from app.main import app


def test_single_use_delivery_and_session_reset(accounts, monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("LOCAL_MAILBOX", str(tmp_path))
    (admin, _), (member, actor) = accounts
    public = TestClient(app)
    invite = "/api/v1/admin/invitations"
    recovery = "/api/v1/auth/recovery-requests"
    reset = "/api/v1/auth/password-resets"
    body = {"email": f"{uuid4()}@example.org", "display_name": "Invited Analyst"}
    assert public.post("/auth/register", json=body).status_code == 404
    assert member.post(invite, json=body).status_code == 403

    def delivered():
        (mail,) = tmp_path.glob("*.eml")
        assert mail.stat().st_mode & 0o077 == 0
        code = (
            message_from_bytes(mail.read_bytes(), policy=default)
            .get_content()
            .splitlines()[1]
        )
        mail.unlink()
        return code

    def expire(code):
        with connect() as conn:
            digest = conn.execute(
                """UPDATE password_reset_tokens SET expires_at=now()-interval '1 minute'
                WHERE token_hash=%s RETURNING token_hash""",
                (token_digest(code),),
            ).fetchone()[0]
            assert digest != code

    password = "synthetic-reset-" + uuid4().hex

    def submit(code):
        return public.post(reset, json={"new_password": password, "code": code})

    assert admin.post(invite, json=body).status_code == 202
    code = delivered()
    expire(code)
    assert submit(code).status_code == 400
    assert admin.post(invite, json=body).status_code == 202
    code = delivered()
    assert submit(code).status_code == 204
    assert submit(code).status_code == 400
    assert admin.post(invite, json=body).status_code == 409
    assert (
        public.post(
            "/auth/login", json={"email": body["email"], "password": password}
        ).status_code
        == 200
    )
    email = member.get("/auth/me").json()["email"]
    unknown = public.post(recovery, json={"email": f"{uuid4()}@example.org"})
    assert unknown.status_code == 202 and not list(tmp_path.iterdir())
    for expired in (True, False):
        result = public.post(recovery, json={"email": email})
        assert result.status_code == 202 and result.json() == unknown.json()
        code = delivered()
        assert code not in result.text
        if expired:
            expire(code)
            assert submit(code).status_code == 400
        else:
            assert submit(code).status_code == 204
            assert submit(code).status_code == 400
    assert member.get("/auth/me").status_code == 401
    with connect() as conn:
        assert verify_password(
            conn.execute(
                "SELECT password_hash FROM users WHERE user_id=%s", (actor,)
            ).fetchone()[0],
            password,
        )


def test_workspace_isolation_role_and_profile(accounts):
    (admin, aid), (analyst, uid) = accounts
    url = "/api/v1/workspaces"
    profile = "/api/v1/users/me"
    foreign = admin.get(profile).json()
    assert (
        analyst.patch(
            profile, json={"display_name": "Other", "user_id": str(aid)}
        ).status_code
        == 422
    )
    assert analyst.patch(profile, json={"display_name": "Reader"}).json()[
        "user_id"
    ] == str(uid)
    assert admin.get(profile).json() == foreign

    def create(client):
        return client.post(url, json={"name": "Private", "slug": uuid4().hex}).json()[
            "workspace_id"
        ]

    first, second = create(analyst), create(admin)
    assert [w["workspace_id"] for w in analyst.get(url).json()] == [first]
    members = f"{url}/{first}/members"
    assert admin.get(members).status_code == 404
    target = {"email": foreign["email"], "role": "standard_user"}
    assert analyst.post(f"{url}/{second}/members", json=target).status_code == 403
    assert (
        analyst.post(members, json={**target, "role": "platform_admin"}).status_code
        == 422
    )
    assert analyst.post(members, json=target).status_code == 200
    assert (
        admin.post(members, json={**target, "role": "workspace_admin"}).status_code
        == 403
    )
    assert analyst.delete(f"{members}/{uid}").status_code == 403
    assert analyst.post(members, json={**target, "role": "operator"}).status_code == 200
    assert analyst.delete(f"{members}/{aid}").status_code == 204
    assert len(admin.get(url).json()) == 1
    with connect() as conn:
        assert conn.execute(
            """SELECT 1 FROM audit_events WHERE actor_user_id=%s AND outcome='denied'
            AND action_key='member.assign' AND resource_id=%s""",
            (uid, second),
        ).fetchone()


def test_credentials_are_personal_one_time_and_revocable(accounts):
    (other, _), (owner, uid) = accounts
    path = "/api/v1/api-credentials"
    assert (
        owner.post(path, json={"label": "Research", "scope": "trade"}).status_code
        == 422
    )
    response = owner.post(path, json={"label": "Research", "expires_in_days": 1})
    assert (
        response.status_code == 201 and response.headers["cache-control"] == "no-store"
    )
    token = response.json()["token"]
    identifier = response.json()["credential_id"]
    assert token not in owner.get(path).text
    assert other.get(path).json() == []
    with connect() as conn:
        assert conn.execute(
            "SELECT user_id, token_hash FROM api_credentials WHERE api_credential_id=%s",
            (identifier,),
        ).fetchone() == (uid, token_digest(token))
    bearer = TestClient(app, headers={"Authorization": "Bearer " + token})
    assert bearer.get("/api/v1/users/me").json()["user_id"] == str(uid)
    assert bearer.get(path).status_code == 401
    url = path + "/" + identifier
    assert other.request("DELETE", url, json={"confirm": True}).status_code == 404
    assert owner.delete(url).status_code == 422
    assert owner.request("DELETE", url, json={"confirm": True}).status_code == 204
    assert bearer.get("/api/v1/users/me").status_code == 401
    assert token not in owner.get("/api/v1/users/me/audit-events").text
    assert owner.get(path).json()[0]["revoked_at"]


@pytest.mark.parametrize(
    ("action", "status"),
    [("data-exports", "queued"), ("deletion-requests", "approved")],
)
def test_privacy_requires_review_and_preserves_records(accounts, action, status):
    (reviewer, _), (owner, uid) = accounts
    path = "/api/v1/privacy/" + action
    assert owner.post(path, json={"confirm": False}).status_code == 422
    response = owner.post(path, json={"confirm": True})
    assert response.status_code == 202
    identifier = response.json()["request_id"]
    check = "/api/v1/privacy/requests/" + identifier
    review = "/api/v1/admin/privacy-requests/" + identifier + "/review"
    assert reviewer.get(check).status_code == 404
    assert owner.get(check).json()["status"] in ("under_review", "pending_review")
    decision = {"confirm": True, "decision": "approve"}
    assert owner.post(review, json=decision).status_code == 403
    assert reviewer.post(review, json=decision).json()["status"] == status
    assert reviewer.post(review, json=decision).status_code == 404
    assert owner.get(check).json()["status"] == status
    assert owner.get("/auth/me").status_code == 200
    with connect() as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM audit_events WHERE resource_id=%s", (identifier,)
            ).fetchone()[0]
            == 2
        )


def test_warm_login_reference_workload(accounts, monkeypatch, record_property):
    import os
    import time
    from app.auth import hash_password

    if os.getenv("E2E_PERFORMANCE") != "1":
        pytest.skip("Opt-in local timing run")
    (_, _), (owner, uid) = accounts
    email = owner.get("/auth/me").json()["email"]
    password = uuid4().hex
    with connect() as conn:
        conn.execute(
            "UPDATE users SET password_hash=%s WHERE user_id=%s",
            (hash_password(password), uid),
        )
    client = TestClient(app, client=("192.0.2.123", 6543))
    samples = []
    for _ in range(21):
        start = time.perf_counter()
        assert (
            client.post(
                "/auth/login", json={"email": email, "password": password}
            ).status_code
            == 200
        )
        samples.append(round(1000 * (time.perf_counter() - start), 1))
        assert client.post("/auth/logout").status_code == 204
    samples = samples[1:]
    record_property("login_ms", samples)
    assert sorted(samples)[18] <= 2000


def test_delivery_disabled_and_private_input_is_omitted(accounts, monkeypatch):
    (admin, _), (other, _) = accounts
    monkeypatch.delenv("LOCAL_MAILBOX", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    for email in [other.get("/auth/me").json()["email"], "unknown@example.org"]:
        assert (
            admin.post(
                "/api/v1/auth/recovery-requests", json={"email": email}
            ).status_code
            == 503
        )
    marker = "private-invalid-code"
    response = admin.post(
        "/api/v1/auth/password-resets",
        json={"code": marker, "new_password": "marker9!"},
    )
    assert (
        response.status_code == 422
        and marker not in response.text
        and "marker9!" not in response.text
    )


def test_admin_and_personal_audit_are_distinct(accounts):
    (admin, _), (member, actor) = accounts
    assert (
        member.patch(
            "/api/v1/users/me", json={"display_name": "Updated member"}
        ).status_code
        == 200
    )
    assert member.get("/api/v1/admin/audit-events").status_code == 403
    rows = admin.get("/api/v1/admin/audit-events").json()
    assert any(
        row["actor_user_id"] == str(actor) and row["action_key"] == "profile.update"
        for row in rows
    )
    assert all("details_redacted" not in row for row in rows)
    assert all(
        row["action_key"] != "profile.update"
        for row in admin.get("/api/v1/users/me/audit-events").json()
    )


def test_session_time_zone_persistence(accounts):
    (admin, _), (member, _) = accounts
    url = "/api/v1/users/me"
    body = {"display_name": "Reader", "timezone_name": "UTC"}
    assert member.patch(url, json=body).json()["timezone_name"] == "UTC"
    assert (
        member.patch(url, json={**body, "timezone_name": "Invalid"}).status_code == 422
    )
    assert member.patch(url, json={"display_name": "New name"}).status_code == 200
    assert member.get(url).json()["timezone_name"] == "UTC"
    assert admin.get(url).json()["timezone_name"] == "Asia/Kolkata"


def test_personal_dashboard_layout(accounts):
    (admin, _), (member, _) = accounts
    url = "/api/v1/workspaces"
    workspace = member.post(url, json={"name": "Research", "slug": uuid4().hex}).json()[
        "workspace_id"
    ]
    read = "/api/v1/dashboard/widgets?workspace_id=" + workspace
    save = "/api/v1/dashboard/layout"
    layout = member.get(read).json()
    assert layout["version"] == 0 and len(layout["widgets"]) == 4
    assert admin.get(read).status_code == 403
    assert admin.put(save, json=layout).status_code == 403
    widgets = [{"key": "runs", "wide": True}, {"key": "market", "wide": False}]
    assert member.put(save, json={**layout, "widgets": widgets * 2}).status_code == 422
    layout["widgets"] = widgets
    assert member.put(save, json=layout).status_code == 200
    assert member.put(save, json=layout).status_code == 409
    assert member.get(read).json() == {**layout, "version": 1}
    target = {
        "email": admin.get("/api/v1/users/me").json()["email"],
        "role": "standard_user",
    }
    assert member.post(f"{url}/{workspace}/members", json=target).is_success
    assert admin.get(read).json()["version"] == 0
    assert member.put(save, json={**layout, "version": 1, "widgets": []}).is_success
    assert member.get(read).json()["widgets"] == []
    assert member.put(save, json={**layout, "version": 1}).status_code == 409


def test_profile_package_review_expiry_and_isolation(accounts):
    (admin, _), (owner, _) = accounts
    base = "/api/v1/privacy/"
    confirm = {"confirm": True}

    def submit():
        return owner.post(base + "data-exports", json=confirm).json()["request_id"]

    def review(rid, decision):
        return admin.post(
            "/api/v1/admin/privacy-requests/" + rid + "/review",
            json={**confirm, "decision": decision},
        )

    rid = submit()
    url = base + "requests/" + rid + "/download"
    assert owner.post(url, json=confirm).status_code == 404
    assert review(rid, "reject").is_success
    assert owner.post(url, json=confirm).status_code == 404
    rid = submit()
    url = base + "requests/" + rid + "/download"
    assert review(rid, "approve").is_success
    assert admin.post(url, json=confirm).status_code == 404
    assert owner.post(url, json={"confirm": False}).status_code == 422
    file = owner.post(url, json=confirm)
    assert file.headers["cache-control"] == "no-store"
    assert set(file.json()["profile"]) == {
        "display_name",
        "email",
        "user_id",
        "timezone_name",
    }
    assert (
        file.json()["profile"]["email"] == owner.get("/api/v1/users/me").json()["email"]
    )
    assert owner.get(base + "requests/" + rid).json()["status"] == "ready"
    assert owner.get(base + "requests").json()[0]["expires_at"]
    with connect() as conn:
        conn.execute(
            "UPDATE data_export_requests SET artifact_expires_at=now()-interval '1 second' WHERE data_export_request_id=%s",
            (rid,),
        )
    assert owner.post(url, json=confirm).status_code == 404
    assert owner.get(base + "requests/" + rid).json()["status"] == "expired"
    assert owner.get(base + "requests").json()[0]["status"] == "expired"
    own = admin.post(base + "data-exports", json=confirm).json()["request_id"]
    assert review(own, "approve").status_code == 404
