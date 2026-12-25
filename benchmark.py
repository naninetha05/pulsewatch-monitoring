"""Run in a fresh Python process. Uses disposable SQLite or a dedicated empty PostgreSQL CI database."""

import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from statistics import median


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bench.db"
        pg = os.getenv("PW_TEST_PG") == "1" and os.getenv("GITHUB_ACTIONS") == "true"
        url = "postgresql+psycopg://postgres:ci@localhost:5432/bench" if pg else "sqlite:///" + path.as_posix()
        os.environ.update(
            PULSEWATCH_DATABASE_URL=url,
            PULSEWATCH_PUBLIC_IDS="[1]",
            PULSEWATCH_API_KEY="bench",
            PULSEWATCH_PUBLIC_RATE_LIMIT="500",
        )

        def migrate(version):
            subprocess.run([sys.executable, "-m", "alembic", "upgrade", version], check=True)

        migrate("v2")
        if pg:
            import psycopg

            with psycopg.connect(url.replace("+psycopg", "")) as conn:
                conn.execute("""INSERT INTO monitors SELECT n,n::text,'https://example.org/',60,true,now()
                              FROM generate_series(1,50) n""")
                conn.execute("""INSERT INTO metrics(monitor_id,latency_ms,status_code,up,recorded_at)
                 SELECT m,n%250,200,true,now()-n*interval '1 minute'
                 FROM generate_series(1,50) m CROSS JOIN generate_series(1,20000) n""")
        else:
            db = sqlite3.connect(path)
            with db:
                for mid in range(1, 51):
                    db.execute(
                        "INSERT INTO monitors VALUES (?,?, 'https://example.org/',60,1,CURRENT_TIMESTAMP)",
                        (mid, str(mid)),
                    )
                    db.execute(
                        """WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<20000)
                      INSERT INTO metrics(monitor_id,latency_ms,status_code,up,recorded_at)
                      SELECT ?,n%250,200,1,datetime('now','-'||(20000-n)||' minutes') FROM seq""",
                        (mid,),
                    )
            db.close()
        migrate("head")
        from fastapi.testclient import TestClient
        from sqlalchemy import event

        from app.database import engine
        from app.main import app

        counter = []

        @event.listens_for(engine, "before_cursor_execute")
        def count(*args):
            counter.append(1)

        with TestClient(app, headers={"X-API-Key": "bench"}) as c:
            for route in ("/api/v1/dashboard?days=7", "/api/v1/dashboard?days=30", "/public/status"):
                response = c.get(route)
                response.raise_for_status()
                if "30" in route:
                    assert sum(row["samples"] for row in response.json()["services"]) == 1000000
                times = []
                for _ in range(20):
                    counter.clear()
                    start = time.perf_counter()
                    c.get(route).raise_for_status()
                    times.append((time.perf_counter() - start) * 1000)
                print(
                    route,
                    "median ms",
                    round(median(times), 1),
                    "p95 ms",
                    round(sorted(times)[18], 1),
                    "SQL",
                    len(counter),
                    flush=True,
                )
            with engine.begin() as conn:
                conn.exec_driver_sql(
                    """INSERT INTO metrics(monitor_id,latency_ms,status_code,up,recorded_at)
                    SELECT 2,1,200,true,now() FROM generate_series(1,280000)"""
                    if pg
                    else """WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM seq WHERE n<280000)
                  INSERT INTO metrics(monitor_id,latency_ms,status_code,up,recorded_at)
                  SELECT 2,1,200,1,CURRENT_TIMESTAMP FROM seq"""
                )
            tracemalloc.start()
            start = time.perf_counter()
            c.delete("/api/v1/monitors/2").raise_for_status()
            print(
                "delete 300k seconds",
                round(time.perf_counter() - start, 3),
                "peak Python MB",
                round(tracemalloc.get_traced_memory()[1] / 1e6, 2),
            )
            tracemalloc.stop()
        engine.dispose()


if __name__ == "__main__":
    main()
