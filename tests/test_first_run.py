import os
import socket
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

import quickstart
from app import main, models, worker
from app.config import Settings, settings
from app.database import SessionLocal, engine
from app.probes import Policy


def test_launch_order(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith(("PULSEWATCH_", "COMPOSE_")) or key == "POSTGRES_PASSWORD":
            monkeypatch.delenv(key)
    monkeypatch.setattr(quickstart, "ROOT", tmp_path)
    calls = []

    def record(args, **kwargs):
        assert kwargs["check"]
        calls.append(args[4])
        if args[4] == "exec":
            assert kwargs["input"] == quickstart.FIRST_CHECK
            assert "http://api:8000/health" in kwargs["input"]

    monkeypatch.setattr(quickstart.subprocess, "run", record)
    assert quickstart.main() == 0
    assert calls == ["version", "build", "up", "exec"]
    assert (tmp_path / ".env").exists()


def test_preflight(monkeypatch, client):
    for url in ["http://*.example.org", "https://user:pwd@test.com", "http://example.org:0", "http://a b"]:
        with pytest.raises(ValueError):
            worker.approved_url(url)
    worker.validate_policy("http://api:8000/health", Policy())
    with pytest.raises(ValueError):
        worker.validate_policy("http://example.org", Policy(headers={"Authorization": "private"}))
    with pytest.raises(ValueError):
        worker.validate_policy("https://example.org", Policy(proxy="http://user:pwd@test.com"))
    with pytest.raises(ValueError):
        Settings(encryption_key="bad-key")
    key = Fernet.generate_key().decode()
    with pytest.raises(ValueError):
        Settings(encryption_key=key, api_key=key)
    monkeypatch.setattr(settings, "require_https", True)
    assert client.get("/").status_code == 403
    assert client.get("https://testserver/").status_code == 200
    assert client.get("/health").status_code == 200


def test_indicators(client):
    now = time.time()
    with SessionLocal.begin() as db:
        db.add(models.WorkerState(id="w", last_seen=now, version="test"))
        for i in range(3):
            m = models.Monitor(name=str(i), target_url="https://example.org/", approval=True)
            db.add(m)
            db.flush()
            db.add(models.Lease(key=f"monitor:{m.id}", token="test", until=now + (100 if i == 0 else -999)))
            if i == 2:
                db.add(models.Maintenance(monitor_id=m.id, start=now - 1, end=now + 100, note="planned"))
        db.add(models.Delivery(body="private", due=now))
        db.add(models.Delivery(body="private", due=now, failed=True))
    info = client.get("/api/v1/admin/diagnostics").json()
    assert info["database"] == "Connected" and info["worker"] == "Online"
    assert info["active_leases"] == info["overdue_leases"] == info["queued"] == info["failed"] == 1
    assert "private" not in str(info)


def test_postgres_connection_refused():
    # Reserve a local port without listening. Never touch the configured DB.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        offline = create_engine(
            f"postgresql+psycopg://probe@127.0.0.1:{sock.getsockname()[1]}/offline?connect_timeout=2"
        )
        with Session(offline) as db, pytest.raises(HTTPException) as err:
            main.ready(db)
        offline.dispose()
    assert err.value.status_code == 503 and err.value.detail == "Database unavailable"


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="PostgreSQL CI")
def test_postgres_disconnect_recovery(client):
    with SessionLocal() as db:
        db.execute(text("SELECT 1"))
        db.connection().connection.driver_connection.close()
        with pytest.raises(HTTPException) as err:
            main.ready(db)
        assert err.value.status_code == 503
    assert client.get("/ready").status_code == 200


def test_worker_batch(client, monkeypatch):
    url = "https://example.org/"
    with SessionLocal.begin() as db:
        db.add_all(models.Monitor(name=str(i), target_url=url, interval_seconds=300) for i in range(16))
    batch = worker.due({url}, limit=16)
    monkeypatch.setattr(worker, "probe", lambda _: worker.MetricIn(status_code=200, latency_ms=1))
    start = time.monotonic()
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda item: worker.perform(item, None), batch))
    elapsed = time.monotonic() - start
    with SessionLocal() as db:
        assert len(set(db.scalars(select(models.Metric.monitor_id)))) == 16
    assert not worker.due({url})
    print(f"Local stub throughput: {16 / elapsed:.1f} checks/s")
