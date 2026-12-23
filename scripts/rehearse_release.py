"""Offline local process switch on an isolated database, using trusted extracted bundles."""

import argparse
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys

from check_local import database
from run_live_e2e import free_port, stop, wait_for


@contextmanager
def services(bundle: Path, db_env: dict[str, str]):
    api_port, web_port = free_port(), free_port()
    api_url = f"http://127.0.0.1:{api_port}"
    web_url = f"http://127.0.0.1:{web_port}"
    clean = {key: db_env[key] for key in ("PATH", "HOME", "TMPDIR") if key in db_env}
    api_vars = {
        k: db_env[k]
        for k in (
            "APP_ENV",
            "COOKIE_SECURE",
            "MFA_SECRET_STORE_BACKEND",
            "PYTHON_DOTENV_DISABLED",
            "AUTH_THROTTLE_SECRET",
            "DATABASE_URL",
        )
    }
    api = web = None
    try:
        api = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--no-access-log",
                "--host",
                "127.0.0.1",
                "--port",
                str(api_port),
            ],
            env={**clean, **api_vars, "WEB_ORIGIN": web_url},
            cwd=bundle / "backend",
        )
        wait_for(api_url + "/openapi.json", api, "API")
        web = subprocess.Popen(
            ["node", "server.js"],
            cwd=bundle / "frontend",
            env={
                **clean,
                "PORT": str(web_port),
                "HOSTNAME": "127.0.0.1",
                "API_BASE_URL": api_url,
                "NEXT_TELEMETRY_DISABLED": "1",
            },
        )
        wait_for(web_url + "/", web, "Web")
        yield api_port, web_port
    finally:
        stop(web)
        stop(api)


def get(port: int, path: str, status: int = 200) -> dict:
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        if response.status != status:
            raise RuntimeError(f"{path} returned {response.status}")
        return json.loads(response.read())
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("previous", type=Path)
    args = parser.parse_args()
    with database() as env:
        subprocess.run(
            [sys.executable, "-m", "app.migrate"],
            cwd=args.candidate / "backend",
            env=env,
            check=True,
        )
        for label, bundle in [
            ("candidate", args.candidate),
            ("rollback", args.previous),
            ("restored", args.candidate),
        ]:
            with services(bundle, env) as (api, web):
                config = get(web, "/api/runtime-config")
                if config["apiBaseUrl"] != f"http://127.0.0.1:{api}":
                    raise RuntimeError("Stale frontend configuration")
                get(api, "/auth/me", 401)
                if (
                    label != "rollback"
                    or "/api/v1/health/ready" in get(api, "/openapi.json")["paths"]
                ):
                    get(api, "/api/v1/health/ready")
                print(
                    f"{label}: startup, runtime origin and anonymous session denial passed"
                )


if __name__ == "__main__":
    main()
