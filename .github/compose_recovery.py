"""Recovery drill for a disposable, freshly generated quickstart project only."""

import os
import re
import subprocess
import time
from pathlib import Path


def compose(*args: str, code: str | None = None) -> str:
    return subprocess.run(
        ["docker", "compose", "-f", "docker-compose.yml", *args],
        input=code,
        text=True,
        stdout=subprocess.PIPE,
        check=True,
        timeout=120,
    ).stdout.strip()


def probe(code: str) -> str:
    return compose("exec", "-T", "api", "python", "-", code=PRELUDE + code)


PRELUDE = """
import os, time, httpx
api=httpx.Client(base_url="http://127.0.0.1:8000",trust_env=False,timeout=8,
                 headers={"X-API-Key":os.environ["PULSEWATCH_API_KEY"]})
def samples():
    return api.get("/api/v1/monitors/1/metrics").raise_for_status().json()
"""


def drill() -> None:
    if any(k.startswith(("COMPOSE_", "PULSEWATCH_")) or k == "POSTGRES_PASSWORD" for k in os.environ):
        raise SystemExit("Use a clean environment for the isolated drill")
    project = Path(".env").read_text().splitlines()[0]
    if not re.fullmatch("COMPOSE_PROJECT_NAME=pulsewatch-[0-9a-f]{12}", project):
        raise SystemExit("Expected an isolated quickstart project")
    original = probe("""
from app.database import SessionLocal
from app.main import ready
from fastapi import HTTPException
from sqlalchemy import text
monitors=api.get("/api/v1/monitors").raise_for_status().json()
assert len(monitors)==1 and monitors[0]["id"]==1 and monitors[0]["target_url"]=="http://api:8000/health"
with SessionLocal() as db:
    assert db.scalar(text("SELECT version()")).startswith("PostgreSQL")
    db.connection().connection.driver_connection.close()
    try:
        ready(db)
    except HTTPException as err:
        assert err.status_code==503
    else:
        raise AssertionError("Closed connection was reported ready")
assert api.get("/ready").status_code==200
print(samples()[0]["id"])
""")
    first = int(original)
    print(f"Postgres disconnect handled, latest sample {first}", flush=True)
    try:
        compose("stop", "db")
        print(
            probe("""
assert api.get("/health").status_code==200
res=api.get("/ready")
assert res.status_code==503 and res.json()["detail"]=="Database unavailable",res.status_code
print("Database offline: health 200, readiness 503")
"""),
            flush=True,
        )
    finally:
        started = time.monotonic()
        compose("start", "db")
    print(
        probe(f"""
from datetime import datetime
restart=time.time()
deadline=time.monotonic()+90
while time.monotonic()<deadline:
    if api.get("/ready").status_code==200:
        rows=samples()
        assert any(m["id"]=={first} for m in rows)
        if any(m["id"]>{first} and m["status_code"]==200 and m["up"]
               and datetime.fromisoformat(m["recorded_at"]).timestamp()>=restart for m in rows):
            assert api.get("/api/v1/admin/diagnostics").json()["worker"]=="Online"
            print("Readiness 200, history retained, new healthy sample",rows[0]["id"])
            break
    time.sleep(2)
else:
    raise AssertionError("No successful post-restart probe")
""")
    )
    print(f"Database restart to verified check: {time.monotonic() - started:.1f}s")


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["--disposable"]:
        raise SystemExit("Only run with --disposable inside the temporary quickstart checkout")
    drill()
