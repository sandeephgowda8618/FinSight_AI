"""FIN-83 / TC_OPS_001. The database test requires a migrated disposable cluster."""

import os
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app

LIVE = "/api/v1/health/live"
READY = "/api/v1/health/ready"


def test_live_is_process_only_and_readiness_fails_closed(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with TestClient(app) as client:
        live = client.get(LIVE)
        assert live.status_code == 200
        assert live.json()["data"] == {"status": "live"}
        assert live.headers["cache-control"] == "no-store"
        failed = client.get(READY)
        assert failed.status_code == 503
        assert failed.json()["error"]["code"] == "DEPENDENCY_UNAVAILABLE"
        assert failed.json()["request_id"] != live.json()["request_id"]


def test_ready_recovers_and_optional_outage_does_not_block(monkeypatch):
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    with TestClient(app) as client:
        with monkeypatch.context() as bad:
            bad.setenv("DATABASE_URL", "synthetic-private-marker")
            failed = client.get(READY)
            assert failed.status_code == 503
            assert "synthetic-private-marker" not in failed.text
        ready = client.get(READY)
        assert ready.status_code == 200
        assert ready.json()["data"] == {
            "status": "ready",
            "postgresql": "available",
            "ollama": "not_configured",
        }
        monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:1")
        degraded = client.get(READY)
        assert degraded.status_code == 200
        assert degraded.json()["data"]["status"] == "degraded"
        assert degraded.json()["data"]["ollama"] == "unavailable"
        assert "127.0.0.1" not in degraded.text
        monkeypatch.setenv("AUTH_THROTTLE_SECRET", "")
        assert client.get(READY).status_code == 503


def test_probe_limits_are_independent(monkeypatch):
    monkeypatch.setattr("app.health.monotonic", lambda: 100)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with TestClient(app, client=("192.0.2.4", 1234)) as client:
        for _ in range(60):
            assert client.get(LIVE).status_code == 200
        limited = client.get(LIVE)
        assert limited.status_code == 429
        assert int(limited.headers["retry-after"]) > 0
        assert client.get(READY).status_code == 503
        monkeypatch.setattr("app.health.monotonic", lambda: 160)
        assert client.get(LIVE).status_code == 200


def test_health_openapi_contract():
    paths = app.openapi()["paths"]
    for path, name in [(LIVE, "get_health_live"), (READY, "get_health_ready")]:
        operation = paths[path]["get"]
        assert operation["operationId"] == name
        assert not operation.get("security")
        responses = operation["responses"]
        assert "429" in responses
        assert ("503" in responses) == (path == READY)
        assert "$ref" in responses["200"]["content"]["application/json"]["schema"]


@pytest.mark.parametrize(
    "origin",
    ["file:///private", "http://user@localhost", "http://[", "https://host/path"],
)
def test_invalid_ollama_config_is_not_contacted(monkeypatch, origin):
    from app.health import _ollama_status

    monkeypatch.setenv("OLLAMA_BASE_URL", origin)
    assert _ollama_status() == "unavailable"


@pytest.mark.skipif(
    os.getenv("TEST_LOCAL_OLLAMA") != "1", reason="Opt-in Ollama outage drill"
)
def test_local_ollama_outage_and_recovery(monkeypatch, tmp_path, accounts):
    """Use only a private child process. Never stop an operator's Ollama service."""
    import socket

    (admin, _), _ = accounts
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        host = f"127.0.0.1:{sock.getsockname()[1]}"
    monkeypatch.setenv("OLLAMA_BASE_URL", f"http://{host}")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "OLLAMA_HOST": host,
        "OLLAMA_NO_CLOUD": "1",
        "OLLAMA_MODELS": str(tmp_path / "models"),
    }
    with TestClient(app) as client:
        for _ in range(2):
            with subprocess.Popen(
                ["ollama", "serve"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as process:
                try:
                    for attempt in range(20):
                        assert process.poll() is None
                        response = client.get(READY)
                        if response.json()["data"]["ollama"] == "available":
                            break
                        time.sleep(0.3)
                    assert response.json()["data"]["status"] == "ready"
                    listing = admin.get(
                        "/api/v1/settings/models", params={"origin": f"http://{host}"}
                    )
                    assert listing.status_code == 200 and listing.json()["models"] == []
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
            assert client.get(READY).json()["data"]["status"] == "degraded"
            offline = admin.get(
                "/api/v1/settings/models", params={"origin": f"http://{host}"}
            )
            assert offline.status_code == 503 and host not in offline.text
            assert client.get(LIVE).status_code == 200
