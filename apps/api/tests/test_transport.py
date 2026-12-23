"""Local HTTPS deployment drill using a disposable certificate and synthetic identity."""

from http.client import HTTPSConnection
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
import sys

from app.auth import hash_password
from app.database import connect
from app.main import SESSION_COOKIE, app
from fastapi.testclient import TestClient


def test_production_transport(accounts, tmp_path, monkeypatch):
    (_, _), (member, actor) = accounts
    email = member.get("/auth/me").json()["email"]
    password = secrets.token_urlsafe(24)
    with connect() as conn:
        conn.execute(
            "UPDATE users SET password_hash=%s WHERE user_id=%s",
            (hash_password(password), actor),
        )
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    assert TestClient(app).get("/auth/me").status_code == 400
    cert, key = tmp_path / "test-cert.pem", tmp_path / "test-key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
        timeout=15,
    )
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
            "--ssl-certfile",
            str(cert),
            "--ssl-keyfile",
            str(key),
        ]
        with subprocess.Popen(
            command,
            cwd=Path(__file__).resolve().parents[1],
            env={
                **os.environ,
                "WEB_ORIGIN": "https://localhost",
                "PYTHON_DOTENV_DISABLED": "1",
            },
            pass_fds=(fd,),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        ) as server:
            conn = HTTPSConnection(
                *listener.getsockname(),
                context=ssl.create_default_context(cafile=str(cert)),
                timeout=10,
            )
            try:
                conn.request(
                    "POST",
                    "/auth/login",
                    json.dumps({"email": email, "password": password}),
                    {"Content-Type": "application/json", "Origin": "https://localhost"},
                )
                response = conn.getresponse()
                result = response.read()
                assert response.status == 200
                cookie = SimpleCookie(response.getheader("Set-Cookie"))[SESSION_COOKIE]
                assert (
                    cookie["secure"]
                    and cookie["httponly"]
                    and cookie["samesite"].lower() == "lax"
                )
                assert cookie.value.encode() not in result
                conn.request(
                    "GET",
                    "/auth/me",
                    headers={"Cookie": f"{SESSION_COOKIE}={cookie.value}"},
                )
                me = conn.getresponse()
                assert me.status == 200 and json.loads(me.read())["user_id"] == str(
                    actor
                )
            finally:
                conn.close()
                server.terminate()
                try:
                    logs, _ = server.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    raise
    assert cookie.value not in logs and password not in logs
