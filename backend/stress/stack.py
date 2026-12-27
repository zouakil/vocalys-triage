"""Isolated copies of the application for tests.

  python -m stress.stack infra              start the throwaway database (5545) and FHIR server (8086)
  python -m stress.stack run NAME PORT      run one copy (ports 8110-8119), database "s_NAME", empty at each start
  python -m stress.stack run NAME PORT keep same, but keep the data from the previous run
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import psycopg

BACKEND = Path(__file__).resolve().parents[1]
ADMIN = "postgresql://stress:stress@127.0.0.1:5545/stress"
FHIR = "http://127.0.0.1:8086/fhir"


def database(name: str, fresh: bool = True) -> str:
    db = f"s_{name}"
    assert db.isidentifier()
    with psycopg.connect(ADMIN, autocommit=True) as c:
        if fresh:
            c.execute(f"DROP DATABASE IF EXISTS {db} WITH (FORCE)")
        if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,)).fetchone():
            c.execute(f"CREATE DATABASE {db}")
    return f"postgresql+psycopg://stress:stress@127.0.0.1:5545/{db}"


def environment(name: str, fresh: bool = True, **extra: str) -> dict:
    data = Path(tempfile.gettempdir()) / "triage_stress" / name
    data.mkdir(parents=True, exist_ok=True)
    return os.environ | {"DATABASE_URL": database(name, fresh), "DATA_DIR": str(data), "FHIR_URL": FHIR,
                         "TRIAGE_BACKGROUND": "1", "PYTHONUTF8": "1", "DEMO": "1"} | extra


def start(name: str, port: int, fresh: bool = True, wait: float = 60, **extra: str) -> subprocess.Popen:
    """Start a copy and wait until it answers. Stop it with .terminate() or .kill()."""
    assert 8110 <= port <= 8119, "test ports are 8110 to 8119"
    env = environment(name, fresh, **extra)
    log = open(Path(env["DATA_DIR"]) / "server.log", "a", encoding="utf-8")
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "stress.fake_app:app", "--port", str(port)], cwd=BACKEND, env=env,
                         stdout=log, stderr=log)
    end = time.time() + wait
    while time.time() < end and p.poll() is None:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=2).is_success:
                return p
        except httpx.HTTPError:
            time.sleep(0.3)
    p.kill()
    raise RuntimeError(f"copy {name} did not start, see {log.name}")


def infra() -> None:
    subprocess.run(["docker", "compose", "-f", str(BACKEND.parent / "docker-compose.test.yml"), "up", "-d", "--wait", "db"], check=True)
    subprocess.run(["docker", "compose", "-f", str(BACKEND.parent / "docker-compose.test.yml"), "up", "-d", "fhir"], check=True)
    for _ in range(120):
        try:
            if httpx.get(f"{FHIR}/metadata", timeout=5).is_success:
                return print("ready")
        except httpx.HTTPError:
            pass
        time.sleep(1)
    raise RuntimeError("FHIR test server did not start")


if __name__ == "__main__":
    if sys.argv[1] == "infra":
        infra()
    else:
        proc = start(sys.argv[2], int(sys.argv[3]), fresh="keep" not in sys.argv)
        print(f"http://127.0.0.1:{sys.argv[3]} pid {proc.pid}", flush=True)
        try:
            proc.wait()
        finally:
            proc.kill()
