from uuid import uuid4

import psycopg
import pytest

from app.database import connect
from app.migrate import MIGRATIONS, migrate


def test_replay_and_changed_migration_detection(tmp_path):
    with connect() as conn:
        history = conn.execute(
            "SELECT * FROM finsight_migrations ORDER BY name"
        ).fetchall()
    assert len(history) == len(list(MIGRATIONS.glob("*.sql")))
    migrate()
    for path in MIGRATIONS.glob("*.sql"):
        (tmp_path / path.name).write_text(path.read_text())
    first = next(tmp_path.glob("0001*"))
    first.write_text("-- simulated drift\n" + first.read_text())
    with pytest.raises(RuntimeError, match="history"):
        migrate(tmp_path)
    with connect() as conn:
        assert (
            conn.execute("SELECT * FROM finsight_migrations ORDER BY name").fetchall()
            == history
        )


def test_run_and_health_constraints(accounts):
    (_, actor), _ = accounts
    with connect() as conn:
        for sql, arguments, expected in [
            (
                "INSERT INTO execution_runs(execution_type,workspace_id) VALUES ('check',%s)",
                (uuid4(),),
                psycopg.errors.ForeignKeyViolation,
            ),
            (
                "INSERT INTO service_health_checks(service_key,status) VALUES ('test','misleading')",
                (),
                psycopg.errors.CheckViolation,
            ),
        ]:
            with pytest.raises(expected), conn.transaction():
                conn.execute(sql, arguments)
        sql = """INSERT INTO execution_runs(initiated_by_user_id,execution_type,idempotency_key)
                 VALUES (%s,'check','same-key')"""
        conn.execute(sql, (actor,))
        with pytest.raises(psycopg.errors.UniqueViolation), conn.transaction():
            conn.execute(sql, (actor,))
