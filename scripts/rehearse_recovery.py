"""Exercise an extracted trusted release against two disposable clusters only."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest, sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import psycopg
from psycopg import sql

from check_local import database
from rehearse_release import get, services


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify_archive(path, expected):
    if digest(path) != expected:
        raise RuntimeError("Backup checksum mismatch")


def snapshot(env):
    tables = {}
    with psycopg.connect(env["DATABASE_URL"]) as db:
        names = db.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public'"
        ).fetchall()
        for (name,) in names:
            rows = db.execute(
                sql.SQL("SELECT to_jsonb(t)::text FROM public.{} t ORDER BY 1").format(
                    sql.Identifier(name)
                )
            )
            checksum = sha256()
            for (row,) in rows:
                checksum.update(row.encode() + b"\n")
            tables[name] = (rows.rowcount, checksum.hexdigest())
    return tables


def exercise(api, web, credentials):
    conn = HTTPConnection("127.0.0.1", api, timeout=10)
    try:
        conn.request(
            "POST",
            "/auth/login",
            json.dumps(credentials),
            {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{web}"},
        )
        response = conn.getresponse()
        if response.status != 200 or not response.getheader("Set-Cookie"):
            raise RuntimeError(f"Restored login failed ({response.status})")
        cookie = response.getheader("Set-Cookie").split(";")[0]
        response.read()
    finally:
        conn.close()

    def sample(_):
        start = perf_counter()
        client = HTTPConnection("127.0.0.1", api, timeout=10)
        try:
            client.request(
                "GET", "/api/v1/dashboard/summary", headers={"Cookie": cookie}
            )
            response = client.getresponse()
            request_id = response.getheader("X-Request-ID")
            if (
                response.status != 200
                or not request_id
                or not response.getheader("X-Correlation-ID")
                or "observed_at" not in json.loads(response.read())
            ):
                raise RuntimeError(
                    f"Invalid restored dashboard response ({response.status})"
                )
            return (perf_counter() - start) * 1000, request_id
        finally:
            client.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = sorted(pool.map(sample, range(20)))
    if len({key for _, key in results}) != 20:
        raise RuntimeError("Duplicate request IDs")
    return {"requests": 20, "workers": 4, "p95_ms": round(results[18][0], 2)}


def drill(bundle, vectors):
    backend = bundle / "backend"
    sys.path.insert(0, str(backend))
    from app.auth import hash_password

    with database() as source, database() as target, TemporaryDirectory() as temp:
        migrate = [sys.executable, "-m", "app.migrate"]
        subprocess.run(migrate, cwd=backend, env=source, check=True)
        subprocess.run(
            [sys.executable, "-m", "app.demo_market"],
            cwd=backend,
            env=source,
            check=True,
        )
        credentials = {
            "email": "drill@example.com",
            "password": secrets.token_urlsafe(32),
        }
        with psycopg.connect(source["DATABASE_URL"], autocommit=True) as db:
            if vectors:
                db.execute((backend / "migrations/optional/vector.sql").read_text())
                db.execute("CREATE TABLE drill_probe (sample vector(3))")
                db.execute("INSERT INTO drill_probe VALUES ('[1,2,3]')")
            actor = db.execute(
                """INSERT INTO users (email,password_hash,display_name,account_status)
                VALUES (%s,%s,'Recovery drill','active') RETURNING user_id""",
                (credentials["email"], hash_password(credentials["password"])),
            ).fetchone()[0]
            db.execute(
                """INSERT INTO audit_events(actor_user_id,action_key,resource_type,outcome)
                VALUES (%s,'recovery','user','success')""",
                (actor,),
            )
            db.execute(
                "INSERT INTO execution_runs(initiated_by_user_id,execution_type,status) VALUES (%s,'drill','completed')",
                (actor,),
            )
        before = snapshot(source)
        archive = Path(temp) / "drill.dump"
        start = perf_counter()
        subprocess.run(
            ["pg_dump", "-Fc", "-f", str(archive), source["DATABASE_URL"]], check=True
        )
        dumped = perf_counter()
        expected = digest(archive)
        with psycopg.connect(source["DATABASE_URL"]) as db:
            db.execute(
                "UPDATE users SET display_name='After backup' WHERE user_id=%s",
                (actor,),
            )
        verify_archive(archive, expected)
        restoring = perf_counter()
        subprocess.run(
            [
                "pg_restore",
                "--single-transaction",
                "--no-owner",
                "--no-privileges",
                "-d",
                target["DATABASE_URL"],
                str(archive),
            ],
            check=True,
        )
        restored = perf_counter()
        subprocess.run(migrate, cwd=backend, env=target, check=True)
        if before != snapshot(target):
            raise RuntimeError("Restored public table contents differ")
        with services(bundle, target) as (api, web):
            ready = "/api/v1/health/ready"
            get(api, ready)
            metrics = exercise(api, web, credentials)
            with psycopg.connect(target["DATABASE_URL"], autocommit=True) as db:
                db.execute("SET lock_timeout='3s'")
                db.execute("ALTER TABLE report_data_snapshots RENAME TO drill_hidden")
                try:
                    get(api, ready, 503)
                    get(api, "/api/v1/health/live")
                finally:
                    db.execute(
                        "ALTER TABLE drill_hidden RENAME TO report_data_snapshots"
                    )
            get(api, ready)
        return {
            "public_tables_verified": len(before),
            "rows_verified": sum(v[0] for v in before.values()),
            "vectors": vectors,
            "dump_ms": round((dumped - start) * 1000),
            "restore_ms": round((restored - restoring) * 1000),
            "dashboard": metrics,
            "readiness": [200, 503, 200],
            "liveness_during_fault": 200,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--vectors", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = json.dumps(drill(args.bundle.resolve(), args.vectors), indent=2)
    if args.output:
        args.output.write_text(report + "\n")
    print(report)
