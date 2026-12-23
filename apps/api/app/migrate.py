"""Apply ordered application migrations to a new or previously managed database."""

from hashlib import sha256
from pathlib import Path
import re

from app.database import connect

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def migrate(directory: Path = MIGRATIONS) -> None:
    files = sorted(directory.glob("*.sql"))
    if not files:
        raise RuntimeError("Application migrations missing")
    scripts = []
    for index, path in enumerate(files, 1):
        sql = path.read_text(encoding="utf-8")
        if not path.name.startswith(f"{index:04d}_"):
            raise RuntimeError("Missing or duplicate migration number")
        # Only the runner owns the transaction, including its history row.
        match = re.fullmatch(
            r"(?:\s*--[^\n]*\n)*\s*BEGIN;\s*(.*?)\s*COMMIT;\s*", sql, re.S
        )
        if not match or re.search(r"(?im)^\s*(?:BEGIN|COMMIT|ROLLBACK);", match[1]):
            raise RuntimeError(f"Unexpected transaction boundaries in {path.name}")
        scripts.append((path.name, sha256(sql.encode()).hexdigest(), match[1]))

    with connect() as conn:
        conn.execute("SET LOCAL lock_timeout='5s'")
        conn.execute("SET LOCAL statement_timeout='60s'")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('finsight.migrations'))")
        conn.execute("""CREATE TABLE IF NOT EXISTS finsight_migrations (
            name TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
        previous = conn.execute(
            "SELECT name,checksum FROM finsight_migrations ORDER BY name"
        ).fetchall()
        if previous != [(name, digest) for name, digest, _ in scripts[: len(previous)]]:
            raise RuntimeError("Applied migration history does not match the checkout")
        if not previous and conn.execute("SELECT to_regclass('users')").fetchone()[0]:
            raise RuntimeError(
                "Unmanaged schema detected. Review installed migrations before upgrading."
            )
        for name, digest, sql in scripts[len(previous) :]:
            print("Applying", name)
            conn.execute(sql, prepare=False)
            conn.execute(
                "INSERT INTO finsight_migrations(name,checksum) VALUES (%s,%s)",
                (name, digest),
            )
    print(f"Validated {len(scripts)} application migrations")


if __name__ == "__main__":
    migrate()
