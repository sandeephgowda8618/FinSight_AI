"""Optional integration drill using a disposable PostgreSQL cluster and private Ollama process."""

from contextlib import contextmanager
import json
import os
import socket
import subprocess
import sys
import time
from urllib.request import build_opener, ProxyHandler


@contextmanager
def service():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        host = f"127.0.0.1:{sock.getsockname()[1]}"
    origin = "http://" + host
    env = {
        **os.environ,
        "OLLAMA_HOST": host,
        "OLLAMA_NO_CLOUD": "1",
        "OLLAMA_NUM_PARALLEL": "1",
    }
    proc = subprocess.Popen(
        ["ollama", "serve"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        opener = build_opener(ProxyHandler({}))
        for _ in range(60):
            if proc.poll() is not None:
                raise RuntimeError("Private Ollama service exited")
            try:
                with opener.open(origin + "/api/tags", timeout=1) as response:
                    models = json.load(response)["models"]
                break
            except OSError:
                time.sleep(0.25)
        else:
            raise RuntimeError("Private Ollama did not start")
        if not any(m["name"] == "llama3.1:latest" for m in models):
            raise RuntimeError(
                "This drill requires an already installed llama3.1:latest"
            )
        yield origin
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def main():
    from check_local import ROOT, database

    with database() as env, service() as origin:
        env["TEST_RESEARCH_ORIGIN"] = origin
        subprocess.run(["sh", "scripts/bootstrap_db.sh"], cwd=ROOT, env=env, check=True)
        subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-s", "apps/api/tests/test_research.py"],
            cwd=ROOT,
            env=env,
            check=True,
        )


if __name__ == "__main__":
    main()
