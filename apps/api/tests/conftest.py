from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from app.auth import new_session_token, session_expiry
from app.database import connect
from app.main import SESSION_COOKIE, app


@pytest.fixture
def accounts(monkeypatch):
    monkeypatch.setenv("COOKIE_SECURE", "false")
    users = []
    for admin in (True, False):
        token, digest = new_session_token()
        with connect() as conn:
            actor = conn.execute(
                """INSERT INTO users(email,display_name,platform_role_id)
                VALUES (%s,'Synthetic',(SELECT role_id FROM roles WHERE role_key='platform_admin' AND %s))
                RETURNING user_id""",
                (f"{uuid4()}@example.org", admin),
            ).fetchone()[0]
            conn.execute(
                """INSERT INTO auth_sessions(user_id,refresh_token_hash,expires_at)
                VALUES (%s,%s,%s)""",
                (actor, digest, session_expiry(60)),
            )
        client = TestClient(app)
        client.cookies.set(SESSION_COOKIE, token)
        users.append((client, actor))
    try:
        yield users
    finally:
        with connect() as conn:
            for client, actor in users:
                client.close()
                conn.execute(
                    "UPDATE users SET account_status='deleted',deleted_at=now() WHERE user_id=%s",
                    (actor,),
                )
