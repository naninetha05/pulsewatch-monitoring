"""Exercise real Alembic revisions against disposable databases."""

import os
import sqlite3
import subprocess
import sys

import pytest


@pytest.mark.parametrize("source", ["fresh", "v1", "unstamped", "v2"])
def test_upgrade(tmp_path, source):
    path = tmp_path / "upgrade.db"
    env = dict(os.environ, PULSEWATCH_DATABASE_URL="sqlite:///" + path.as_posix())

    def alembic(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], env=env, check=True)

    if source != "fresh":
        alembic("upgrade", "v2")
        db = sqlite3.connect(path)
        with db:
            db.executescript("""
                INSERT INTO monitors VALUES(8,'legacy','https://example.org/',60,1,CURRENT_TIMESTAMP);
                INSERT INTO metrics VALUES(1,8,15,200,1,CURRENT_TIMESTAMP);
                INSERT INTO metrics VALUES(2,8,1e999,500,0,CURRENT_TIMESTAMP);
                INSERT INTO alerts VALUES(1,8,'warning','existing alert',0,CURRENT_TIMESTAMP);
            """)
            if source != "v2":
                db.execute("DROP TABLE alembic_version")
            if source == "v1":
                for table in ("accounts", "channels", "leases", "deliveries", "audit", "events", "maintenance"):
                    db.execute("DROP TABLE " + table)
            else:
                db.execute("INSERT INTO accounts VALUES(1,'old','admin','digest',NULL,0)")
                db.execute("DROP INDEX IF EXISTS ix_deliveries_due")
                db.execute("INSERT INTO channels VALUES(1,'opaque')")
                db.execute("INSERT INTO deliveries VALUES(1,8,1,'Reminder [critical]',1,2)")
        db.close()
    alembic("upgrade", "head")
    alembic("upgrade", "head")
    alembic("check")
    db = sqlite3.connect(path)
    try:
        assert "ix_deliveries_due" in {r[1] for r in db.execute("PRAGMA index_list(deliveries)")}
        assert {r[2] for r in db.execute("PRAGMA foreign_key_list(deliveries)")} == {"monitors", "channels"}
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == ("explain_09",)
        if source != "fresh":
            assert db.execute("SELECT id,name FROM monitors").fetchall() == [(8, "legacy")]
            assert db.execute("SELECT samples,successful,latency_sum FROM metric_hours").fetchall() == [(1, 1, 15)]
            assert db.execute("SELECT original_id,monitor_id FROM quarantined_metrics").fetchall() == [(2, 8)]
            assert db.execute("SELECT message FROM alerts").fetchone() == ("existing alert",)
            assert db.execute("SELECT id FROM metrics").fetchall() == [(1,)]
            if source != "v1":
                assert db.execute("SELECT sent_at FROM deliveries").fetchone() == (0,)
                assert db.execute("SELECT digest FROM accounts").fetchone() == ("digest",)
                assert db.execute("SELECT kind,severity,attempts FROM deliveries").fetchone() == (
                    "reminder",
                    "critical",
                    2,
                )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO metrics(monitor_id,latency_ms,status_code,up,recorded_at) "
                "VALUES(8,1e999,200,1,CURRENT_TIMESTAMP)"
            )
    finally:
        db.close()
