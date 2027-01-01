"""v2.5 reliability contracts. Only disposable databases and loopback targets."""

import gzip
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import models as m
from app import notify, worker
from app.config import Settings, settings
from app.database import SessionLocal
from app.main import app
from app.probes import Policy, run

URL = "https://example.org/"
API = "/api/v1/monitors"


@pytest.fixture
def server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("X-Secret")))
            try:
                if self.path == "/header":
                    self.wfile.write(b"HTTP/1.1 200 OK\r\nX-Padding: ")
                else:
                    self.send_response(302 if self.path == "/start" else 200)
                    if self.path == "/start":
                        self.send_header("Location", "/end")
                    if self.path == "/end":
                        self.send_header("Content-Encoding", "gzip")
                    self.end_headers()
                    if self.path == "/json":
                        self.wfile.write(b'{"ready":true}')
                    if self.path == "/end":
                        self.wfile.write(gzip.compress(b"ready" + b"a" * 2000000))
                    if self.path != "/body":
                        return
                for _ in range(150):
                    self.wfile.write(b"x")
                    time.sleep(0.03)
            except OSError:
                pass

    class Server(ThreadingHTTPServer):
        request_queue_size = 32

    with Server(("127.0.0.1", 0), Handler) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}", seen
        finally:
            http.shutdown()
            thread.join(2)


def test_deadline_redirect_and_bounded_gzip(server):
    base, seen = server
    assert run(base + "/start", Policy()).outcome == "down"
    assert run(base + "/start", Policy(redirects=[base + "/other"])).outcome == "down"
    assert (
        run(base + "/start", Policy(redirects=[base + "/end"], headers={"X-Secret": "a"}, keyword="ready")).outcome
        == "up"
    )
    assert seen[-2:] == [("/start", "a"), ("/end", None)]
    assert run(base + "/json", Policy(json_equals={"ready": True})).outcome == "up"
    assert run(base + "/json", Policy(json_equals={"ready": 1})).outcome == "down"
    for path in ["/header", "/body"]:
        result = run(base + path, Policy(timeout=0.25, keyword="never"))
        assert result.outcome == "down" and 150 < result.total_ms < 1000


@pytest.mark.parametrize("blocked", ["maintenance", "slow"])
def test_continuous_worker_fairness(client, server, blocked):
    base, _ = server
    policies = {base + path: Policy(timeout=0.35) for path in ("/header", "/ok")}
    now = time.time()
    with SessionLocal.begin() as db:
        for i in range(9):
            item = m.Monitor(name=str(i), target_url=base + ("/header" if i < 8 else "/ok"))
            db.add(item)
            db.flush()
            if i < 8 and blocked == "maintenance":
                for duration in [30, 60]:
                    db.add(m.Maintenance(monitor_id=item.id, start=now - 1, end=now + duration, note="pause"))
        ninth = item.id
    stop = threading.Event()
    task = threading.Thread(target=worker.serve, args=(policies, set(policies), False, stop), daemon=True)
    task.start()
    try:
        until = time.monotonic() + 15
        while time.monotonic() < until:
            with SessionLocal() as db:
                if db.scalar(select(m.Metric.up).where(m.Metric.monitor_id == ninth)):
                    if blocked == "maintenance":
                        assert db.query(m.Metric).count() == 1
                        db.query(m.Maintenance).update({"end": now})
                        db.commit()
                        assert len(worker.due(set(policies))) == 8
                    break
            time.sleep(0.05)
        else:
            pytest.fail("Ninth monitor was starved")
    finally:
        stop.set()
        task.join(6)
        assert not task.is_alive()


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "https://me@example.org",
        "https://host/#secret",
        "https://",
        "https://host:99999",
        "https://bad host",
    ],
)
def test_ai_validation(url):
    with pytest.raises(ValueError):
        Settings(ai_url=url)


def test_metrics_and_compaction(client, monkeypatch, capsys):
    monkeypatch.setattr(settings, "metrics_token", "x" * 32)
    assert client.get("/metrics").status_code == 401
    worker.heartbeat("retired", 8)
    with SessionLocal.begin() as db:
        db.get(m.WorkerState, "retired").last_seen = 1
    monkeypatch.setattr(sys, "argv", ["worker", "--preview-retention"])
    worker.main()
    assert "cutoff_utc" in json.loads(capsys.readouterr().out)
    worker.cleanup()
    worker.cleanup()
    body = client.get("/metrics", headers={"Authorization": "Bearer " + "x" * 32}).text
    assert "pulsewatch_delivery_failures_total 8" in body
    assert "pulsewatch_workers_live 0" in body


def test_duplicate_and_token_scope(client):
    data = dict(name="cron", target_url=URL, probe_kind="heartbeat", interval_seconds=86400, grace_seconds=120)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: client.post(API, json=data), range(2)))
    assert sorted(r.status_code for r in results) == [201, 409]
    mid = next(r.json()["id"] for r in results if r.status_code == 201)
    path = f"{API}/{mid}"
    token = client.post(path + "/heartbeat-token").json()["token"]
    assert client.post(path + "/ping", headers={"X-Heartbeat-Token": token}).status_code == 204
    assert client.delete(path, headers={"X-API-Key": token}).status_code == 401
    client.post(path + "/heartbeat-token").raise_for_status()
    assert client.post(path + "/ping", headers={"X-Heartbeat-Token": token}).status_code == 403
    assert token not in client.get(API).text
    assert client.get("/api/v1/admin/diagnostics").status_code == 200


def test_browser_session_and_csrf(client):
    key = client.post("/api/v1/admin/users", json={"name": "viewer", "role": "viewer"}).json()["api_key"]
    headers = {"X-PulseWatch": "dashboard"}
    with TestClient(app, base_url="https://local.test") as browser:
        r = browser.post("/api/v1/session", headers={**headers, "X-API-Key": key})
        assert not r.json()["access_token"] and "HttpOnly" in r.headers["set-cookie"]
        assert browser.get(API).status_code == 401
        assert browser.get(API, headers=headers).status_code == 200
        assert browser.get("/api/v1/session", headers=headers).json()["role"] == "viewer"
        assert browser.get("/api/v1/admin/diagnostics", headers=headers).status_code == 403
        assert browser.delete("/api/v1/session", headers={**headers, "Origin": "https://other.test"}).status_code == 401
        assert browser.delete("/api/v1/session", headers=headers).status_code == 204
        assert browser.get(API, headers=headers).status_code == 401


@pytest.mark.parametrize("bypass", [True, False])
def test_recovery_inside_quiet_window(client, monkeypatch, bypass):
    monkeypatch.setattr(settings, "encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "confirmations", 1)
    hour = time.gmtime().tm_hour
    dest = notify.Destination(
        kind="webhook", url=URL, quiet_start=(hour - 1) % 24, quiet_end=(hour + 2) % 24, critical_bypass=bypass
    )
    notify.configure(json.dumps([dest.model_dump()]))
    sender = Mock()
    monkeypatch.setattr(notify, "send", sender)
    mid = client.post(API, json=dict(name="store", target_url=URL)).json()["id"]
    for status in (503, 200):
        client.post(f"{API}/{mid}/metrics", json=dict(status_code=status, latency_ms=1)).raise_for_status()
        notify.dispatch()
    if bypass:
        assert [a.args[1].split()[0] for a in sender.call_args_list] == ["Opened", "Closed"]
    else:
        sender.assert_not_called()
        status = client.get("/api/v1/admin/deliveries").json()
        assert any(row["deferred"] for row in status)
        notify.configure(json.dumps([dict(kind="webhook", url=URL)]))
        with SessionLocal.begin() as db:
            db.query(m.Delivery).update({"due": 0})
        notify.dispatch()
        assert sender.call_count == 1 and "Summary" in sender.call_args.args[1]


def test_retry_and_crash_key(client, monkeypatch):
    monkeypatch.setattr(settings, "encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "confirmations", 1)
    notify.configure(json.dumps([dict(kind="webhook", url=URL)]))
    mid = client.post(API, json=dict(name="app", target_url=URL)).json()["id"]
    client.post(f"{API}/{mid}/metrics", json=dict(status_code=503, latency_ms=1)).raise_for_status()
    sent = []

    class Crash(BaseException):
        pass

    def accept(dest, body):
        sent.append(dest._delivery_key)
        if len(sent) == 1:
            raise Crash()

    monkeypatch.setattr(notify, "send", accept)
    with pytest.raises(Crash):
        notify.dispatch()
    with SessionLocal.begin() as db:
        db.query(m.Delivery).update({"due": 0})
    notify.dispatch()
    assert sent[0] and sent[0] == sent[1]
    timeline = client.get("/api/v1/admin/deliveries").json()[0]["timeline"]
    assert [e["state"] for e in timeline] == ["claimed", "claimed", "accepted"]
    response = httpx.Response(429, headers={"Retry-After": "3600"}, request=httpx.Request("GET", URL))
    with pytest.raises(httpx.HTTPStatusError) as info:
        response.raise_for_status()
    assert notify.retry_delay(info.value, 1) == 3600


def test_simulator_decisions(client, monkeypatch):
    import shutil
    import subprocess
    from datetime import timedelta

    from app.config import AlertRule
    from app.incidents import record

    if not shutil.which("node"):
        pytest.skip("Node required for cross-language simulator checks")
    vectors = json.loads(subprocess.check_output(["node", "tests/demo.cjs", "--vectors"]))
    assert len(vectors) == 194
    base = m.utcnow()
    with SessionLocal() as db:
        for n, (rule, rows) in enumerate(vectors):
            monitor = m.Monitor(name=f"case{n}", target_url=URL)
            db.add(monitor)
            db.flush()
            monkeypatch.setattr(settings, "alert_rules", {monitor.name: AlertRule(**rule)})
            elapsed = 0
            previous = True
            for row in rows:
                assert row["at"] == elapsed
                code = row["code"]
                record(
                    db,
                    monitor,
                    m.Metric(
                        monitor_id=monitor.id,
                        recorded_at=base + timedelta(seconds=elapsed),
                        status_code=code,
                        up=code == 200,
                        latency_ms=10,
                    ),
                )
                assert (
                    bool(db.scalar(select(m.Alert.id).filter_by(monitor_id=monitor.id, resolved=False))) == row["open"]
                )
                elapsed += rule.get("retry_seconds", 60) if code == 503 and previous else 60
                previous = code == 200


def test_monitor_specific_policy_and_dashboard(client, monkeypatch):
    monkeypatch.setattr(settings, "confirmations", 1)
    policy = Policy(alternates={"tcp": {"kind": "tcp"}})
    for kind, threshold in (("http", 10), ("tcp", 50), ("dns", 90)):
        mid = client.post(API, json=dict(target_url=URL, name=kind, probe_kind=kind, slow_ms=threshold)).json()["id"]
        client.post(f"{API}/{mid}/metrics", json=dict(status_code=200, latency_ms=25)).raise_for_status()
    worker.inventory({URL}, {URL: policy})
    data = client.get("/api/v1/dashboard").json()["services"]
    by_name = {s["name"]: s for s in data}
    assert by_name["http"]["incident_id"] and not by_name["tcp"]["incident_id"]
    assert by_name["dns"]["approval"] is False
    assert by_name["http"]["approval"] and by_name["tcp"]["approval"]
    assert worker.selected(m.Monitor(target_url=URL, probe_kind="tcp"), {URL: policy}).kind == "tcp"


def test_manifest(tmp_path):
    import os
    import subprocess

    env = dict(os.environ, PULSEWATCH_DATABASE_URL="sqlite:///" + (tmp_path / "new.db").as_posix())
    for args in (
        ["alembic", "upgrade", "head"],
        ["app.setup", "validate", "deploy/example.yaml"],
        ["app.setup", "apply", "deploy/example.yaml"],
    ):
        subprocess.run([sys.executable, "-m", *args], env=env, check=True)
    assert subprocess.run([sys.executable, "-m", "app.setup", "apply", "deploy/example.yaml"], env=env).returncode


def test_worker_missing_alert(client, monkeypatch):
    from app.main import check_workers

    send = Mock()
    monkeypatch.setattr(notify, "send", send)
    check_workers(URL)
    check_workers(URL)
    assert send.call_count == 1
    worker.heartbeat("live")
    check_workers(URL)
    assert send.call_count == 1


def test_setup_command(client, monkeypatch):
    from app import setup
    from app.config import load

    monkeypatch.setattr(sys, "argv", ["setup", "apply", "deploy/example.yaml"])
    monkeypatch.setenv("PULSEWATCH_CONFIG", "deploy/example.yaml")
    monkeypatch.delenv("PULSEWATCH_POLICY_JSON", raising=False)
    monkeypatch.setenv("PULSEWATCH_POLICY_JSON", "{}")
    for key in ["RETENTION_DAYS", "CONFIRMATIONS", "RECOVERY_CONFIRMATIONS"]:
        monkeypatch.setenv("PULSEWATCH_" + key, "2")
    assert load().retention_days == 2
    setup.main()
    assert len(client.get(API).json()) == 1
    with pytest.raises(SystemExit):
        setup.main()


def test_echo(monkeypatch):
    import shutil
    import subprocess

    monkeypatch.setattr(shutil, "which", lambda _: sys.executable)
    command = Mock(return_value=subprocess.CompletedProcess([], 0, b"ttl=90"))
    monkeypatch.setattr(subprocess, "run", command)
    assert run("http://127.0.0.1", Policy(kind="icmp")).outcome == "up"
    assert command.call_args.args[0][-1] == "127.0.0.1"


@pytest.mark.parametrize("utc, deferred", [
    ("2026-03-08T06:59:59Z", True),
    ("2026-03-08T07:00:00Z", False),
    ("2026-11-01T05:30:00Z", True),
    ("2026-11-01T06:30:00Z", True),
    ("2026-11-01T07:00:00Z", False),
])
def test_local_quiet_time_across_dst(monkeypatch, utc, deferred):
    dest = notify.Destination(kind="webhook", url=URL, quiet_timezone="America/New_York",
                              quiet_start=1, quiet_end=2)
    now = datetime.fromisoformat(utc).timestamp()
    clock = Mock()
    clock.time.return_value = now
    sent = Mock()
    monkeypatch.setattr(notify, "time", clock)
    monkeypatch.setattr(notify, "decode", lambda _: dest)
    monkeypatch.setattr(notify, "send", sent)
    item = m.Delivery(kind="opened", severity="warning", body="test")
    notify._attempt(item, Mock(), Mock())
    assert item.deferred is deferred
    assert sent.call_count == int(not deferred)
    if deferred:
        assert item.due == now + 60 - now % 60


def test_retry_hour_and_quiet_minutes(client, monkeypatch):
    monkeypatch.setattr(settings, "encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "confirmations", 1)
    dest = notify.Destination(
        kind="webhook", url=URL, quiet_start=23, quiet_start_minute=30, quiet_end=1, quiet_end_minute=5
    )
    assert not notify.quiet(dest, 23, 29) and notify.quiet(dest, 23, 30)
    assert notify.quiet(dest, 1, 4) and not notify.quiet(dest, 1, 5)
    notify.configure(json.dumps([dict(kind="webhook", url=URL)]))
    mid = client.post(API, json=dict(name="app", target_url=URL)).json()["id"]
    client.post(f"{API}/{mid}/metrics", json=dict(status_code=503, latency_ms=1)).raise_for_status()
    initial = time.time() + 1
    clock = Mock()
    clock.time.return_value = initial
    monkeypatch.setattr(notify, "time", clock)
    deliver = Mock(side_effect=TimeoutError())
    monkeypatch.setattr(notify, "send", deliver)
    while clock.time.return_value < initial + 3600:
        assert notify.dispatch() == 1
        with SessionLocal() as db:
            row = db.query(m.Delivery).one()
            assert not row.failed and row.due > clock.time.return_value
            clock.time.return_value = row.due
    deliver.side_effect = None
    assert notify.dispatch() == 0
    with SessionLocal() as db:
        assert db.query(m.Delivery).one().sent_at >= initial + 3600
