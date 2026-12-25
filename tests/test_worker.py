from datetime import timedelta
from unittest.mock import Mock

import httpx
import pytest

from app import models, worker
from app.database import SessionLocal
from app.schemas import MetricIn

url = "https://example.org/"


def create(client):
    return client.post("/api/v1/monitors", json={"name": "store", "target_url": url}).json()["id"]


def test_schedule(client, monkeypatch):
    mid = create(client)
    check = Mock(return_value=MetricIn(status_code=200, latency_ms=20))
    monkeypatch.setattr(worker, "probe", check)

    assert tick({"https://example.org/other"}) == 0
    assert tick({url}) == 1
    assert tick({url}) == 0
    expire()
    assert tick({url}) == 1
    client.patch(f"/api/v1/monitors/{mid}", json={"enabled": False})
    assert tick({url}) == 0
    assert check.call_count == 2


def test_failure_and_recovery(client, monkeypatch):
    create(client)
    monkeypatch.setattr(httpx.Client, "stream", Mock(side_effect=httpx.ConnectError("offline")))
    assert tick({url}) == 1
    row = client.get("/api/v1/overview").json()[0]
    assert row["state"] == "Down" and row["latest"]["status_code"] == 0
    expire()
    monkeypatch.setattr(worker, "probe", lambda _: MetricIn(status_code=204, latency_ms=10))
    assert tick({url}) == 1
    assert client.get("/api/v1/alerts?resolved=false").json() == []
    with SessionLocal() as db:
        for sample in db.query(models.Metric):
            sample.recorded_at -= timedelta(minutes=3)
        db.commit()
    assert client.get("/api/v1/overview").json()[0]["state"] == "Stale"


def test_changed_target_discards_sample(client, monkeypatch):
    mid = create(client)

    def change(_):
        client.patch(f"/api/v1/monitors/{mid}", json={"target_url": "https://example.org/new"})
        return MetricIn(status_code=200, latency_ms=100)

    monkeypatch.setattr(worker, "probe", change)
    assert tick({url}) == 0
    assert client.get("/api/v1/overview").json()[0]["state"] == "Waiting"


@pytest.mark.parametrize("bad", ["file:///test", "https://user:pass@example.org", url + "#part"])
def test_invalid_approval(bad):
    with pytest.raises(ValueError):
        worker.approved_url(bad)


def tick(approved):
    return sum(worker.perform(m, None) for m in worker.due(approved))


def expire():
    with SessionLocal() as db:
        db.query(models.Lease).update({"until": 0})
        db.commit()


@pytest.mark.parametrize(
    ("offset", "seconds", "missed"),
    [(0, 30, False), (-5, 30, False), (5.5, 30, False), (0, 180, True), (-5, 180, True), (5.5, 180, True)],
)
def test_heartbeat_offsets(client, monkeypatch, offset, seconds, missed):
    from datetime import timezone

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.probes import Policy

    create(client)
    monitor = worker.due({url})[0]
    now = models.utcnow()
    stamp = (now - timedelta(seconds=seconds)).astimezone(timezone(timedelta(hours=offset)))
    original = Session.scalar

    def session_time(db, query, *args, **kwargs):
        if getattr(query, "selected_columns", None) is not None and list(query.selected_columns.keys()) == [
            "recorded_at"
        ]:
            return stamp
        return original(db, query, *args, **kwargs)

    monkeypatch.setattr(Session, "scalar", session_time)
    monkeypatch.setattr(worker, "utcnow", lambda: now)
    assert bool(worker.perform(monitor, Policy(kind="heartbeat"))) is missed
    with SessionLocal() as db:
        sample = db.scalar(select(models.Metric))
        if missed:
            assert sample.check_kind == "heartbeat" and sample.reason == "No heartbeat for 180 seconds"
        else:
            assert sample is None


def test_no_duplicate_lease_exceptions(client):
    from sqlalchemy import event

    from app.database import engine

    errors = []

    def callback(ctx):
        return errors.append(ctx.original_exception)

    event.listen(engine, "handle_error", callback)
    try:
        first = worker.claim("cleanup", 5)
        assert first
        for _ in range(10):
            assert worker.claim("cleanup", 5) is None
        worker.release("cleanup", "changed")
        assert worker.claim("cleanup", 5) is None
        expire()
        second = worker.claim("cleanup", 5)
        assert second and second != first
        worker.release("cleanup", first)
        assert worker.claim("cleanup", 5) is None
        assert not errors
    finally:
        event.remove(engine, "handle_error", callback)


def test_scheduler_survives_job_failures(client, monkeypatch, caplog):
    import threading
    import time

    create(client)
    bad = "https://broken.example/"
    mid = client.post("/api/v1/monitors", json={"name": "bad", "target_url": bad}).json()["id"]
    stop = threading.Event()
    attempts = []
    sends = []

    def custom_probe(target):
        if target == bad:
            attempts.append(target)
            raise RuntimeError("confidential")
        return MetricIn(status_code=200, latency_ms=10)

    def fake_dispatch(stopping, queue):
        sends.append(1)
        if len(sends) == 1:
            raise ValueError("private")
        return 0

    # Bound the number of iterations while letting pool jobs finish.
    real_sleep = time.sleep
    calls = []

    def pause(_):
        calls.append(1)
        if len(calls) > 100:
            raise AssertionError("scheduler did not recover")
        if len(sends) >= 2 and f"job=probe id={mid}" in caplog.text:
            stop.set()
        real_sleep(0.02)

    monkeypatch.setattr(worker, "probe", custom_probe)
    monkeypatch.setattr(worker, "dispatch", fake_dispatch)
    monkeypatch.setattr(worker.time, "sleep", pause)
    worker.serve({}, {url, bad}, False, stop)
    assert f"job=probe id={mid}" in caplog.text
    assert "job=dispatch" in caplog.text
    assert "confidential" not in caplog.text and "private" not in caplog.text
    with SessionLocal() as db:
        assert db.query(models.WorkerState).one().delivery_failures == 1
        assert db.query(models.Metric).one().status_code == 200
        assert db.get(models.Lease, f"monitor:{mid}").until > time.time()
    assert len(attempts) == 1 and not worker.due({bad})


def test_interrupted_scheduled_check_releases_only_owned_lease(client, monkeypatch):
    import threading

    monitor_id = create(client)
    stop = threading.Event()

    def signal_probe(_):
        stop.set()
        return MetricIn(status_code=200, latency_ms=10)

    monkeypatch.setattr(worker, "probe", signal_probe)
    assert worker.perform(worker.due({url})[0], None, stop) == 1
    with SessionLocal() as db:
        assert db.query(models.Metric).count() == 1
        assert not db.get(models.Lease, f"monitor:{monitor_id}")


def test_sigterm_drains_without_new_checks(client, monkeypatch):
    import signal
    import sys
    import threading

    create(client)
    original = signal.getsignal(signal.SIGTERM)
    ready = threading.Event()
    draining = threading.Event()

    def wait_for_signal(_):
        ready.set()
        assert draining.wait(5)
        return MetricIn(status_code=200, latency_ms=10)

    def signal_handler(_):
        assert ready.wait(5)
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        draining.set()

    monkeypatch.setattr(worker, "probe", wait_for_signal)
    monkeypatch.setattr(worker.time, "sleep", signal_handler)
    monkeypatch.setattr(sys, "argv", ["worker", "--allow", url])
    worker.main()
    assert signal.getsignal(signal.SIGTERM) == original
    with SessionLocal() as db:
        assert db.query(models.Metric).count() == 1
        assert not db.get(models.Lease, "monitor:1")


def test_host_healthcheck_and_cluster_readiness(client, monkeypatch):
    import sys

    monkeypatch.setattr(worker.settings, "require_worker", True)
    monkeypatch.setattr(worker.settings, "worker_timeout", 60)
    monkeypatch.setattr(worker.socket, "gethostname", lambda: "node_1")
    monkeypatch.setattr(sys, "argv", ["worker", "--healthcheck"])
    assert client.get("/ready").status_code == 503
    with pytest.raises(SystemExit, match="No recent"):
        worker.main()
    worker.heartbeat("node-1:42")
    worker.heartbeat("node_10:42")
    assert client.get("/ready").status_code == 200
    with pytest.raises(SystemExit, match="No recent"):
        worker.main()
    monkeypatch.setattr(sys, "argv", ["worker", "--once"])
    worker.main()
    monkeypatch.setattr(sys, "argv", ["worker", "--healthcheck"])
    worker.main()
    local_id = f"node_1:{worker.os.getpid()}"
    worker.heartbeat(local_id, 2)
    worker.heartbeat(local_id, 1)
    metrics = client.get("/metrics").text
    assert "pulsewatch_workers_live 3" in metrics
    assert "pulsewatch_delivery_failures_total 3" in metrics
    with SessionLocal.begin() as db:
        db.query(models.WorkerState).update({"last_seen": worker.time.time() - 70})
    with pytest.raises(SystemExit, match="No recent"):
        worker.main()
    assert client.get("/ready").status_code == 503


def test_policy_environment_override_and_redaction(client, monkeypatch, tmp_path, capsys):
    import json
    import sys

    serve = Mock()
    monkeypatch.setattr(worker, "serve", serve)
    monkeypatch.setattr(sys, "argv", ["worker", "--once"])
    monkeypatch.setenv("PULSEWATCH_POLICY_JSON", json.dumps({url: {"kind": "heartbeat"}}))
    worker.main()
    assert serve.call_args.args[0][url].kind == "heartbeat"
    assert serve.call_args.args[1] == {url}
    monkeypatch.setenv("PULSEWATCH_POLICY_JSON", json.dumps({url: {"kind": "secret-value"}}))
    with pytest.raises(SystemExit):
        worker.main()
    error = capsys.readouterr().err
    assert "Invalid probe policy" in error and "secret-value" not in error
    policy = tmp_path / "policy.json"
    policy.write_text("{}")
    monkeypatch.setattr(sys, "argv", ["worker", "--once", "--policy", str(policy)])
    worker.main()
    assert serve.call_args.args[:2] == ({}, set())


@pytest.mark.skipif(worker.engine.dialect.name != "postgresql", reason="PostgreSQL session offsets")
@pytest.mark.parametrize("zone", ["UTC", "America/New_York", "Asia/Kolkata"])
def test_postgres_heartbeat_with_session_zone(client, zone):
    from sqlalchemy import event, text

    from app.probes import Policy

    def use_zone(conn):
        conn.execute(text("SELECT set_config('TimeZone', :zone, true)"), {"zone": zone})

    event.listen(worker.engine, "begin", use_zone)
    try:
        create(client)
        with SessionLocal.begin() as db:
            db.query(models.Monitor).one().created_at = models.utcnow() - timedelta(seconds=30)
        monitor = worker.due({url})[0]
        assert (monitor.created_at.utcoffset() == timedelta(0)) == (zone == "UTC")
        assert worker.perform(monitor, Policy(kind="heartbeat")) == 0
        expire()
        with SessionLocal.begin() as db:
            db.query(models.Monitor).one().created_at = models.utcnow() - timedelta(seconds=180)
        assert worker.perform(worker.due({url})[0], Policy(kind="heartbeat")) == 1
    finally:
        event.remove(worker.engine, "begin", use_zone)
