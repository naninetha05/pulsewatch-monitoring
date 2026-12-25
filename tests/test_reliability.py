import time
from datetime import timedelta
from itertools import product

from sqlalchemy import event, select

from app import incidents, reports, worker
from app import models as m
from app.config import settings
from app.database import SessionLocal, engine

API = "/api/v1"
MON = API + "/monitors"


def create(client, name="test"):
    response = client.post(MON, json={"name": name, "target_url": "https://example.org/"})
    assert response.status_code == 201
    return response.json()["id"]


def post(client, mid, code=200, latency=2, **data):
    result = client.post(f"{MON}/{mid}/metrics", json=dict(status_code=code, latency_ms=latency, **data))
    assert result.status_code == 201
    return result.json()


def active(client):
    return [a["severity"] for a in client.get(API + "/alerts?resolved=false").json()]


def test_invalid_values_never_break_reports(client, monkeypatch):
    mid = create(client)
    monkeypatch.setattr(settings, "public_ids", [mid])
    post(client, mid)
    for value in ("NaN", "Infinity", "-Infinity", "-1", "600001", "1e999"):
        r = client.post(
            f"{MON}/{mid}/metrics",
            content='{"latency_ms":' + value + ',"status_code":200}',
            headers={"Content-Type": "application/json"},
        )
        assert r.status_code == 422 and r.json()["detail"]
    for path in (API + "/overview", API + "/report", API + "/dashboard", "/public/status"):
        assert client.get(path).status_code == 200
    assert len(client.get(f"{MON}/{mid}/metrics").json()) == 1


def test_confirmation_properties(client, monkeypatch):
    assert settings.confirmations == 2
    monkeypatch.setattr(SessionLocal, "kw", {**SessionLocal.kw, "autoflush": True})
    mid = create(client)
    # Exhaust all pairs with a reset, including mixed severities in either order.
    for pair in product((200, 0, 503, 1500), repeat=2):
        post(client, mid)
        for i, code in enumerate(pair):
            post(client, mid, 200 if code == 1500 else code, 1500 if code == 1500 else 5)
            expected = [] if i == 0 or 200 in pair else ["warning" if min(pair) == 1500 else "critical"]
            assert active(client) == expected
    client.patch(f"{MON}/{mid}", json={"enabled": False}).raise_for_status()
    assert not active(client)
    assert "pulsewatch_open_alerts 0" in client.get("/metrics").text


def test_ratio_and_recovery(client, monkeypatch):
    mid = create(client)
    monkeypatch.setattr(settings, "failure_threshold", 3)
    monkeypatch.setattr(settings, "recovery_confirmations", 2)
    for i, code in enumerate([503, 200, 503, 200, 503, 200, 200]):
        post(client, mid, code)
        assert active(client) == (["critical"] if i in (4, 5) else [])


def test_expiry_reason_and_status(client):
    mid = create(client)
    for _ in range(2):
        post(client, mid, 200, check_kind="tls", outcome="warning", reason="expires in 3 days")
    assert "expires in 3 days" in client.get(API + "/alerts").json()[0]["message"]
    assert client.get(API + "/report").json()[0]["uptime"] == 100
    for code in (204, 301, 404, 500):
        assert post(client, mid, code)["up"] == (code == 204)


def test_stale_worker_and_retention(client, monkeypatch):
    mid = create(client)
    monkeypatch.setattr(settings, "require_worker", True)
    assert client.get("/ready").status_code == 503
    worker.heartbeat("test", 2)
    assert client.get("/ready").status_code == 200
    old = m.utcnow() - timedelta(days=110)
    with SessionLocal.begin() as db:
        db.get(m.Monitor, mid).created_at = old
        db.add(m.Audit(actor="old", action="test", created_at=old))
        db.add(m.Alert(monitor_id=mid, severity="warning", message="old", resolved=True, created_at=old))
    incidents.mark_stale()
    incidents.mark_stale()
    worker.cleanup()
    assert active(client) == ["warning"]
    body = client.get("/metrics").text
    for key in (
        "stale_monitors 1",
        "workers_live 1",
        "worker_last_seen_seconds ",
        "delivery_failures_total 2",
        "deliveries_pending 0",
    ):
        assert "pulsewatch_" + key in body
    with SessionLocal.begin() as db:
        db.get(m.WorkerState, "test").last_seen = time.time() - 61
        assert db.scalar(select(m.Audit).where(m.Audit.actor == "old")) is None
    assert client.get("/ready").status_code == 503
    assert len(client.get(API + "/alerts").json()) == 1
    post(client, mid)
    assert not active(client)


def test_maintenance_lifecycle(client):
    mid = create(client)
    now = time.time()
    path = f"{MON}/{mid}/maintenance"
    item = dict(start=now - 3, end=now + 60, note="reboot")
    assert client.post(path, json={**item, "end": now + 8 * 86400}).status_code == 422
    saved = client.post(path, json=item).json()
    assert client.get(API + "/maintenance").json() == [saved]
    url = API + "/maintenance/" + str(saved["id"])
    assert client.patch(url, json={"note": "OS upgrade"}).json()["note"] == "OS upgrade"
    assert client.get(API + "/overview").json()[0]["state"] == "Maintenance"
    assert post(client, mid, 503)["maintenance"]
    assert client.get(API + "/report").json()[0]["samples"] == 0
    assert client.delete(url).status_code == 204
    post(client, mid, 503)
    assert active(client) == []
    assert client.get(API + "/report").json()[0]["samples"] == 1
    assert client.delete(url).status_code == 404
    assert client.get(API + "/maintenance").json() == []


def test_dashboard_queries_and_public_cache(client, monkeypatch):
    ids = [create(client, str(i)) for i in range(8)]
    for mid in ids:
        post(client, mid, 200, 10)
        post(client, mid, 404, 20)
    statements = []

    def collect(conn, cursor, statement, *args):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", collect)
    try:
        rows = client.get(API + "/dashboard").json()["services"]
        assert len(statements) <= 5
        assert len(rows) == 8
        assert all((r["uptime"], r["samples"], r["latency"], r["series"]) == (50, 2, 15, [10, 20]) for r in rows)
        monkeypatch.setattr(settings, "public_ids", ids[:1])
        assert len(client.get("/public/status").json()["services"]) == 1
        statements.clear()
        snapshot = client.get("/public/status")
        assert snapshot.status_code == 200
        assert client.get("/public/status", headers={"If-None-Match": snapshot.headers["etag"]}).status_code == 304
        assert len(statements)==2 and all("request_counters" in s for s in statements)
        statements.clear()
        reports.invalidate()
        assert client.get("/public/status").status_code == 200
        assert statements
    finally:
        event.remove(engine, "before_cursor_execute", collect)


def test_delete_and_recreate(client):
    mid = create(client)
    post(client, mid)
    sql = []

    def capture(conn, cursor, statement, *args):
        sql.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        assert client.delete(f"{MON}/{mid}").status_code == 204
        assert len(sql) <= 12
        assert not any("FROM metrics" in q and q.startswith("SELECT") for q in sql)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert create(client) > mid
    assert client.post(f"{MON}/{mid}/metrics", json=dict(status_code=200, latency_ms=5)).status_code == 404


def test_schema_guard_and_lock_contention(client):
    from concurrent.futures import ThreadPoolExecutor

    import pytest

    from app.database import require_schema

    with ThreadPoolExecutor(4) as pool:
        claims = list(pool.map(lambda _: worker.claim("contest", 60), range(8)))
    assert sum(bool(token) for token in claims) == 1
    with engine.begin() as db:
        db.exec_driver_sql("UPDATE alembic_version SET version_num='v2'")
    with pytest.raises(RuntimeError, match="alembic upgrade head"):
        require_schema()


def test_openapi(client):
    for path, routes in client.get("/openapi.json").json()["paths"].items():
        for operation in routes.values():
            for status, response in operation["responses"].items():
                if status in ("200", "201"):
                    assert all(media.get("schema") for media in response["content"].values()), path


def test_sample_correction(client, tmp_path):
    import pytest

    from app.sample_admin import remove

    backup = tmp_path / "sample.json"
    mid = create(client)
    first = post(client, mid)["id"]
    second = post(client, mid, 503)["id"]
    remove(mid, second, backup)
    assert client.get(API + "/report").json()[0]["uptime"] == 100
    with pytest.raises(FileExistsError):
        remove(mid, first, backup)
    assert len(client.get(f"{MON}/{mid}/metrics").json()) == 1
    remove(mid, first, tmp_path / "last.json")
    assert client.get(API + "/report").json()[0]["samples"] == 0


def test_alternating_ratio_default(client, monkeypatch):
    monkeypatch.setattr(settings, "failure_threshold", 3)
    mid = create(client)
    for code in [503, 200] * 10:
        post(client, mid, code)
    assert active(client) == ["critical"]
    post(client, mid, 200)
    assert not active(client)
    assert len(client.get(API + "/alerts").json()) == 1


def test_wait_worker_and_admin_entrypoints(client, monkeypatch, tmp_path):
    import runpy
    import sys
    from unittest.mock import Mock

    import pytest

    from app import database

    mid = create(client)
    ident = post(client, mid)["id"]
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "sample_admin",
            "--monitor",
            str(mid),
            "--sample",
            str(ident),
            "--backup",
            str(tmp_path / "archive.json"),
            "--confirm",
        ],
    )
    runpy.run_module("app.sample_admin", run_name="__main__")
    assert (tmp_path / "archive.json").exists()
    start = Mock()
    monkeypatch.setattr(worker, "main", start)
    monkeypatch.setattr(time, "sleep", Mock())
    monkeypatch.setattr(database, "require_schema", Mock(side_effect=[RuntimeError(), None]))
    runpy.run_module("app.wait_worker", run_name="__main__")
    monkeypatch.setattr(database, "require_schema", Mock(side_effect=RuntimeError()))
    with pytest.raises(SystemExit, match="Migration not ready"):
        runpy.run_module("app.wait_worker", run_name="__main__")
    start.assert_called_once()


def test_online_backup(tmp_path):
    import sqlite3
    from contextlib import closing

    with (
        closing(sqlite3.connect(tmp_path / "live.db")) as src,
        closing(sqlite3.connect(tmp_path / "snapshot.db")) as dst,
    ):
        src.execute("PRAGMA journal_mode=WAL")
        src.execute("PRAGMA wal_autocheckpoint=0")
        src.execute("CREATE TABLE data(value INTEGER)")
        src.execute("INSERT INTO data VALUES (42)")
        src.commit()
        src.backup(dst)
        assert dst.execute("SELECT value FROM data").fetchone() == (42,)
        assert dst.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_client_reuse_and_cookie_isolation():
    from app.http_pool import close_client, http_client

    client = http_client()
    client.cookies.set("secret", "value")
    assert http_client() is client
    assert not client.cookies
    close_client()
    assert client.is_closed
