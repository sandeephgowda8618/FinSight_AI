from uuid import uuid4

import pytest

from app.database import connect
from app.model_provider import Unavailable
from app.operations import process_one


class FakeProvider:
    calls = 0
    fail = 0
    seen = []

    def __init__(self, origin):
        self.origin = origin

    def models(self):
        type(self).calls += 1
        if self.calls <= self.fail:
            raise Unavailable("TEST_SECRET_DO_NOT_LOG_91ac")
        return ["test-model-a", "test-model-b"]

    def infer(self, draft):
        self.models()
        self.seen.append(draft.model)


@pytest.fixture
def origin(monkeypatch):
    FakeProvider.calls = FakeProvider.fail = 0
    FakeProvider.seen = []
    monkeypatch.setattr("app.platform_api.Ollama", FakeProvider)
    value = "http://127.0.0.1:11434"
    monkeypatch.setenv("OLLAMA_BASE_URL", value)
    monkeypatch.setenv("OLLAMA_ALLOWED_ORIGINS", "http://127.0.0.1:1")
    return value


MODELS = "/api/v1/settings/models"


def test_model_lifecycle_and_enforcement(accounts, origin, monkeypatch):
    (admin, actor), (member, other) = accounts
    draft = {"origin": origin, "model": "test-model-b"}
    assert member.patch(MODELS, json=draft).status_code == 403
    assert (
        admin.get(MODELS, params={"origin": origin}).json()["models"]
        == FakeProvider(origin).models()
    )
    saved = admin.patch(MODELS, json=draft)
    assert saved.status_code == 201
    version = {"version_id": saved.json()["version_id"]}
    assert admin.post(MODELS + "/activate", json=version).json()["is_active"]
    for params in [{"temperature": 3}, {"max_tokens": -1}, {"secret": "private"}]:
        assert (
            admin.patch(MODELS, json={**draft, "parameters": params}).status_code == 422
        )
    assert admin.patch(MODELS, json={**draft, "model": "missing"}).status_code == 422
    assert (
        admin.patch(
            MODELS, json={**draft, "origin": "https://unapproved.example"}
        ).status_code
        == 422
    )
    second = admin.patch(MODELS, json={**draft, "model": "test-model-a"}).json()
    FakeProvider.fail = 100
    assert (
        admin.post(
            MODELS + "/activate", json={"version_id": second["version_id"]}
        ).status_code
        == 503
    )
    assert admin.get(MODELS).json()["active"]["version_id"] == version["version_id"]
    FakeProvider.fail = 0
    assert (
        admin.post(
            MODELS + "/activate", json={"version_id": second["version_id"]}
        ).status_code
        == 200
    )
    assert (
        admin.post(
            "/api/v1/settings/config-versions/" + version["version_id"] + "/rollback"
        ).status_code
        == 200
    )
    with connect() as conn:
        assert (
            conn.execute(
                """SELECT count(*) FROM audit_events WHERE actor_user_id=%s
            AND action_key='models.activate' AND resource_id=%s""",
                (actor, version["version_id"]),
            ).fetchone()[0]
            == 2
        )
        assert conn.execute(
            """SELECT 1 FROM audit_events WHERE actor_user_id=%s AND outcome='denied'""",
            (other,),
        ).fetchone()
    job = admin.post(
        MODELS + "/test",
        headers={"Idempotency-Key": str(uuid4())},
        json={"origin": origin, **version},
    ).json()
    assert process_one(FakeProvider)
    assert FakeProvider.seen == ["test-model-b"]
    assert (
        admin.get("/api/v1/execution-runs/" + job["run_id"]).json()["version_id"]
        == version["version_id"]
    )
    from app.model_provider import Ollama

    with pytest.raises(Unavailable):
        Ollama("http://127.0.0.1:1").models()


def due(job_id):
    with connect() as conn:
        conn.execute(
            "UPDATE background_jobs SET available_at=now() WHERE background_job_id=%s",
            (job_id,),
        )


def test_retry_replay_redaction_and_scope(accounts, origin):
    (admin, actor), (member, _) = accounts
    headers = {"Idempotency-Key": "sprint1-retry-test-001"}

    def submit():
        return admin.post(MODELS + "/test", headers=headers, json={"origin": origin})

    queued = submit()
    assert queued.status_code == 202
    job = queued.json()
    assert submit().json() == job
    assert (
        admin.post(
            MODELS + "/test", headers=headers, json={"origin": "http://127.0.0.1:1"}
        ).status_code
        == 409
    )
    FakeProvider.fail = 1
    assert process_one(FakeProvider)
    path = "/api/v1/jobs/" + job["job_id"]
    run = "/api/v1/execution-runs/" + job["run_id"]
    assert admin.get(path).json()["status"] == "retry_wait"
    due(job["job_id"])
    assert process_one(FakeProvider)
    assert submit().json()["run_id"] == job["run_id"]
    assert admin.get(path).json()["attempt_count"] == 2
    result = admin.get(run).json()
    assert result["status"] == "completed"
    assert result["correlation_id"] == queued.headers["X-Correlation-ID"]
    events = admin.get(run + "/events")
    assert [e["step_id"] for e in events.json()] == [
        s["step_id"] for s in result["steps"]
    ]
    assert "TEST_SECRET" not in events.text
    for url in [path, run, run + "/events"]:
        assert member.get(url).status_code == 404
    assert not member.get("/api/v1/jobs").json()
    assert member.get("/api/v1/dashboard/summary").json()["runs"] == {}
    assert admin.get("/api/v1/dashboard/summary").json()["runs"] == {"completed": 1}
    assert admin.get("/api/v1/jobs?limit=0").status_code == 422
    assert admin.get("/api/v1/jobs?limit=1").json()[0]["job_id"] == job["job_id"]
    assert admin.get("/api/v1/jobs?limit=1&offset=1").json() == []
    with connect() as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM execution_runs WHERE initiated_by_user_id=%s",
                (actor,),
            ).fetchone()[0]
            == 1
        )


def test_retry_budget_and_crash_recovery(accounts, origin):
    (admin, _), _ = accounts
    job = admin.post(
        MODELS + "/test",
        headers={"Idempotency-Key": str(uuid4())},
        json={"origin": origin},
    ).json()

    class Crashed(FakeProvider):
        def models(self):
            raise RuntimeError("simulated stop")

    with pytest.raises(RuntimeError):
        process_one(Crashed)
    with connect() as conn:
        conn.execute(
            """UPDATE background_jobs SET locked_at=now()-interval '2 minutes'
                        WHERE background_job_id=%s""",
            (job["job_id"],),
        )
    assert process_one(FakeProvider)
    FakeProvider.fail = 10
    for _ in range(2):
        due(job["job_id"])
        assert process_one(FakeProvider)
    assert not process_one(FakeProvider)
    assert admin.get("/api/v1/jobs/" + job["job_id"]).json()["status"] == "failed"
    result = admin.get("/api/v1/execution-runs/" + job["run_id"]).json()
    assert [s["error_code"] for s in result["steps"]] == [
        "LEASE_EXPIRED",
        "PROVIDER_UNAVAILABLE",
        "PROVIDER_UNAVAILABLE",
    ]


def test_history_read_failure_and_stable_pages(accounts, origin, monkeypatch):
    from app import platform_api
    import psycopg

    (admin, _), _ = accounts
    for _ in range(3):
        assert (
            admin.post(
                MODELS + "/test",
                headers={"Idempotency-Key": str(uuid4())},
                json={"origin": origin},
            ).status_code
            == 202
        )
        assert process_one(FakeProvider)
    url = "/api/v1/jobs?limit=2"
    before = admin.get(url).json()
    second = admin.get(url + "&offset=2").json()
    assert len({row["job_id"] for row in before + second}) == 3

    def timeout():
        raise psycopg.OperationalError("synthetic timeout")

    with monkeypatch.context() as patch:
        patch.setattr(platform_api, "connect", timeout)
        assert admin.get(url).status_code == 503
    assert admin.get(url).json() == before


def test_scoped_roles_cannot_activate_global_settings(accounts, origin):
    (admin, actor), (member, uid) = accounts
    with connect() as conn:
        email = conn.execute(
            "SELECT email FROM users WHERE user_id=%s", (uid,)
        ).fetchone()[0]
    workspace = admin.post(
        "/api/v1/workspaces", json={"name": "Research", "slug": uuid4().hex}
    ).json()
    path = "/api/v1/workspaces/" + workspace["workspace_id"] + "/members"
    for role in ["operator", "standard_user", "workspace_admin"]:
        assert admin.post(path, json={"email": email, "role": role}).status_code == 200
        assert (
            member.patch(
                MODELS,
                json={"origin": origin, "model": "test-model-a"},
                headers={"X-Role": "platform_admin"},
            ).status_code
            == 403
        )
        assert (
            member.post(
                MODELS + "/activate", json={"version_id": str(uuid4())}
            ).status_code
            == 403
        )
    assert (
        admin.patch(
            MODELS,
            json={"origin": origin, "model": "test-model-a", "actor": str(actor)},
        ).status_code
        == 422
    )


def test_authenticated_settings_audit_and_version(accounts, origin, monkeypatch):
    from app.auth import hash_password, token_digest
    from app.main import SESSION_COOKIE, app
    from fastapi.testclient import TestClient
    from uuid import UUID

    (admin, actor), (other, _) = accounts
    email = admin.get("/auth/me").json()["email"]
    password = uuid4().hex
    monkeypatch.setenv("AUTH_THROTTLE_SECRET", uuid4().hex)
    with connect() as conn:
        conn.execute(
            "UPDATE users SET password_hash=%s WHERE user_id=%s",
            (hash_password(password), actor),
        )
    client = TestClient(app)
    login = client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    draft = {"origin": origin, "model": "test-model-a"}
    saved = client.patch(MODELS, json=draft)
    identifier = saved.json()["version_id"]
    assert other.patch(MODELS, json=draft).status_code == 403
    with connect() as conn:
        assert conn.execute(
            """SELECT s.user_id FROM auth_sessions s JOIN ai_config_versions c
            ON s.user_id=c.created_by_user_id JOIN audit_events a ON a.resource_id=c.ai_config_version_id
            WHERE s.refresh_token_hash=%s AND a.actor_user_id=s.user_id AND a.correlation_id=%s
            AND c.ai_config_version_id=%s AND a.outcome='success'""",
            (
                token_digest(login.cookies[SESSION_COOKIE]),
                UUID(saved.headers["X-Correlation-ID"]),
                identifier,
            ),
        ).fetchone() == (actor,)
        assert (
            conn.execute(
                "SELECT count(*) FROM ai_config_versions WHERE created_by_user_id=%s",
                (actor,),
            ).fetchone()[0]
            == 1
        )


def test_secret_bearing_settings_are_reference_only(accounts, monkeypatch, capfd):
    from app.main import app
    from app.secret_store import FakeSecretStore

    store = FakeSecretStore()
    monkeypatch.setattr(app.state, "mfa_secret_store", store, raising=False)
    (owner, uid), (other, _) = accounts
    marker = "TEST_SECRET_DO_NOT_DISPLAY_67ad"
    path = "/api/v1/connections"
    result = owner.post(
        path, json={"connection_name": "Private test", "secret_payload": marker}
    )
    assert result.status_code == 201
    identifier = result.json()["connection_id"]
    with connect() as conn:
        ref, raw = conn.execute(
            """SELECT secret_ref,row_to_json(c)::text FROM user_connections c
                                WHERE connection_id=%s AND user_id=%s""",
            (identifier, uid),
        ).fetchone()
    assert marker not in raw and store.get(ref) == marker.encode()
    assert other.get(path + "/" + identifier).status_code == 404
    for response in (result, owner.get(path), owner.get(path + "/" + identifier)):
        assert marker not in response.text and ref not in response.text
    assert marker not in capfd.readouterr().err


def test_admin_switches_provider_adapters(accounts, origin, monkeypatch):
    (admin, _), _ = accounts

    class Disabled:
        def __init__(self, origin):
            self.origin = origin

        def models(self):
            raise Unavailable("private response")

    assert admin.get(MODELS, params={"origin": origin}).status_code == 200
    monkeypatch.setattr("app.platform_api.Ollama", Disabled)
    response = admin.get(MODELS, params={"origin": origin})
    assert response.status_code == 503 and "private response" not in response.text
    assert admin.get("/api/v1/health/live").status_code == 200
