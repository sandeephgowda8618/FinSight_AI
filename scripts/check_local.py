"""Run tests against a private, temporary PostgreSQL cluster on Unix."""

from contextlib import contextmanager, nullcontext
import argparse
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def database():
    with tempfile.TemporaryDirectory(prefix="finsight-", dir="/tmp") as socket:
        data = f"{socket}/data"
        env = {
            **os.environ,
            "DATABASE_URL": f"postgresql:///postgres?host={socket}&port=5432&user=finsight_test",
            "APP_ENV": "test",
            "OLLAMA_EMBED_MODEL": "",
            "OLLAMA_BASE_URL": "",
            "OLLAMA_ALLOWED_ORIGINS": "",
            "SMTP_HOST": "",
            "LOCAL_MAILBOX": f"{socket}/mail",
            "AUTH_THROTTLE_SECRET": secrets.token_urlsafe(48),
            "MFA_SECRET_STORE_BACKEND": "fake",
            "WEB_ORIGIN": "http://localhost:3000",
            "COOKIE_SECURE": "false",
            "PYTHON_DOTENV_DISABLED": "1",
        }

        def run(*command: str) -> None:
            subprocess.run(command, cwd=ROOT, env=env, check=True)

        run(
            "initdb",
            "-D",
            data,
            "-U",
            "finsight_test",
            "--auth-local=trust",
            "--auth-host=reject",
            "--encoding=UTF8",
            "--no-locale",
        )
        run(
            "pg_ctl",
            "-D",
            data,
            "-l",
            f"{socket}/server.log",
            "-o",
            f"-h '' -k {socket} -p 5432",
            "-w",
            "start",
        )
        try:
            yield env
        finally:
            run("pg_ctl", "-D", data, "-m", "fast", "-w", "stop")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--browser", action="store_true", help="Include UI and live browser tests"
    )
    parser.add_argument(
        "--coverage", action="store_true", help="Write backend line and branch coverage"
    )
    parser.add_argument(
        "--research",
        action="store_true",
        help="Exercise installed pgvector and local llama3.1:latest",
    )
    args = parser.parse_args()
    if args.research:
        from check_research import service
    with database() as env, service() if args.research else nullcontext() as origin:
        env.pop("TEST_RESEARCH_ORIGIN", None)
        if origin:
            env["TEST_RESEARCH_ORIGIN"] = origin

        def run(*command: str) -> None:
            subprocess.run(command, cwd=ROOT, env=env, check=True)

        run("sh", "scripts/bootstrap_db.sh")
        coverage = (
            [
                "--cov=app",
                "--cov-branch",
                "--cov-report=term-missing",
                "--cov-report=xml:coverage.xml",
                "--cov-report=html:htmlcov",
            ]
            if args.coverage
            else []
        )
        run(
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--junitxml=test-results/local.xml",
            *coverage,
        )
        if args.browser:
            run("npm", "--prefix", "apps/web", "run", "test:ui")
            run(sys.executable, "scripts/run_live_e2e.py")


if __name__ == "__main__":
    main()
