"""TC_OPS_002: inspect actual JSON emitted for synthetic HTTP requests."""

from datetime import datetime
import json
import logging
from io import StringIO
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app

MARKER = "TEST_SECRET_DO_NOT_LOG_91ac"


@pytest.fixture
def log_stream(monkeypatch):
    stream = StringIO()
    handler = logging.getLogger("finsight.requests").handlers[0]
    monkeypatch.setattr(handler, "stream", stream)
    return stream


def events(log_stream):
    output = log_stream.getvalue()
    assert MARKER not in output
    assert "private@example.test" not in output
    return [json.loads(line) for line in output.splitlines()]


def test_success_and_validation_logs_share_safe_request_context(log_stream):
    correlation = str(uuid4())
    headers = {
        "X-Correlation-ID": correlation,
        "Authorization": f"Bearer {MARKER}",
        "X-Request-ID": MARKER,
        "X-Step-Up-Code": MARKER,
        "Cookie": f"other={MARKER}",
    }
    with TestClient(app, headers=headers) as client:
        live = client.get(f"/api/v1/health/live?token={MARKER}")
        invalid = client.post(
            "/auth/login",
            json={
                "email": "private@example.test",
                "password": [MARKER],
                "prompt": MARKER,
            },
        )
        unknown = client.get(f"/private/{MARKER}")
        parameter = client.get(f"/api/v1/connections/{MARKER}")
    assert [live.status_code, invalid.status_code, unknown.status_code] == [
        200,
        422,
        404,
    ]
    logs = events(log_stream)
    assert len(logs) == 4
    assert len({entry["request_id"] for entry in logs}) == 4
    for entry, response in zip(logs, (live, invalid, unknown, parameter), strict=True):
        assert entry["request_id"] == response.headers["X-Request-ID"]
        assert (
            entry["correlation_id"]
            == response.headers["X-Correlation-ID"]
            == correlation
        )
        assert entry["status"] == response.status_code
        assert entry["service"] == "finsight-api"
        assert entry["event"] == "http.request"
        assert entry["duration_ms"] >= 0
        assert datetime.fromisoformat(entry["timestamp"]).tzinfo
    assert live.json()["request_id"] == logs[0]["request_id"]
    assert logs[0]["level"] == "INFO" and logs[0]["outcome"] == "success"
    assert logs[1]["level"] == "WARNING" and logs[1]["outcome"] == "rejected"
    assert logs[2]["route"] == "unmatched"
    assert logs[3]["route"] == "/api/v1/connections/{connection_id}"


def test_invalid_correlation_and_dependency_errors_are_safe(log_stream, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with TestClient(app) as client:
        invalid = client.post("/auth/login", headers={"X-Correlation-ID": MARKER})
        unavailable = client.get("/api/v1/health/ready")
    assert invalid.status_code == 400
    assert unavailable.status_code == 503
    rejected, failed = events(log_stream)
    assert UUID(rejected["correlation_id"]) == UUID(invalid.headers["X-Correlation-ID"])
    assert failed["request_id"] == unavailable.json()["request_id"]
    assert failed["level"] == "ERROR" and failed["outcome"] == "failure"


def test_unexpected_error_has_safe_correlatable_response(log_stream, monkeypatch):
    def unavailable():
        raise RuntimeError(MARKER)

    monkeypatch.setattr("app.health._ready", unavailable)
    with TestClient(app) as client:
        response = client.get("/api/v1/health/ready")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    (event,) = events(log_stream)
    assert event["request_id"] == response.headers["X-Request-ID"]
    assert event["status"] == 500


def test_browser_can_read_tracking_headers(log_stream):
    from app.main import web_origin

    with TestClient(app) as client:
        result = client.get("/auth/me", headers={"Origin": web_origin})
    assert result.status_code == 401
    exposed = result.headers["access-control-expose-headers"].lower()
    assert "x-request-id" in exposed and "x-correlation-id" in exposed
    (event,) = events(log_stream)
    assert event["correlation_id"] == result.headers["X-Correlation-ID"]


def test_live_uvicorn_output_omits_sensitive_input():
    """Exercise the release entrypoint on an inherited, ephemeral loopback socket."""
    from http.client import HTTPConnection
    import os
    from pathlib import Path
    import socket
    import subprocess
    import sys

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        fd = listener.fileno()
        command = [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--no-access-log",
            "--fd",
            str(fd),
        ]
        with subprocess.Popen(
            command,
            cwd=Path(__file__).resolve().parents[1],
            pass_fds=(fd,),
            env={**os.environ, "PYTHON_DOTENV_DISABLED": "1"},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        ) as server:
            connection = HTTPConnection(*listener.getsockname(), timeout=10)
            observed = []
            try:
                for method, path in [
                    ("GET", "/api/v1/health/live"),
                    ("POST", "/auth/login"),
                ]:
                    connection.request(
                        method,
                        f"{path}?private={MARKER}",
                        json.dumps({"password": MARKER}) if method == "POST" else None,
                        {
                            "Authorization": f"Bearer {MARKER}",
                            "Content-Type": "application/json",
                        },
                    )
                    response = connection.getresponse()
                    response.read()
                    observed.append(
                        (
                            response.status,
                            response.getheader("X-Request-ID"),
                            response.getheader("X-Correlation-ID"),
                        )
                    )
            finally:
                connection.close()
                server.terminate()
                try:
                    output, _ = server.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    raise
    assert MARKER not in output
    rows = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    assert [item[0] for item in observed] == [200, 422]
    assert [
        (r["status"], r["request_id"], r["correlation_id"]) for r in rows
    ] == observed
