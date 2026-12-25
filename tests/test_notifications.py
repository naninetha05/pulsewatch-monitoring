"""Queue regressions. All provider traffic stays inside mocks."""

import io
import json
import sys
import time
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from cryptography.fernet import Fernet

from app import notify
from app.config import settings
from app.database import SessionLocal
from app.models import Channel, Delivery

URL = "https://alerts.example/secret-route"
HOOK = {"kind": "webhook", "url": URL}


@pytest.fixture
def service(client, monkeypatch):
    monkeypatch.setattr(settings, "encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "confirmations", 1)
    mid = client.post(
        "/api/v1/monitors", json={"name": "cart", "target_url": "https://test.example/private?x=private"}
    ).json()["id"]

    def post(code=503, ms=1):
        response = client.post(f"/api/v1/monitors/{mid}/metrics", json={"status_code": code, "latency_ms": ms})
        assert response.status_code == 201

    return post


def test_failure_cap_and_redaction(client, service, monkeypatch, caplog):
    notify.configure(json.dumps([HOOK]))
    service()
    monkeypatch.setattr(settings, "delivery_max_attempts", 2)
    response = httpx.Response(404, request=httpx.Request("POST", URL))
    post = Mock(return_value=response)
    monkeypatch.setattr(httpx.Client, "post", post)
    for attempt in (1, 2):
        assert notify.dispatch() == 1
        with SessionLocal() as db:
            row = db.query(Delivery).one()
            assert row.last_error == "HTTP_404"
            assert row.attempts == attempt and row.failed == (attempt == 2)
            assert row.due > time.time()
            row.due = 0
            db.commit()
    assert notify.dispatch() == 0
    assert post.call_count == 2
    path = "/api/v1/admin/deliveries"
    info = client.get(path + "?failed=true")
    assert info.json()[0]["last_error"] == "HTTP_404"
    assert URL not in info.text + caplog.text
    assert "body" not in info.json()[0]
    assert client.get(path + "?channel=9876").json() == []
    assert client.get(path, headers={"X-API-Key": "nope"}).status_code == 401
    reader = client.post("/api/v1/admin/users", json={"name": "notify_reader", "role": "viewer"}).json()
    assert client.get(path, headers={"X-API-Key": reader["api_key"]}).status_code == 403
    assert 'reason="HTTP_404"' in client.get("/metrics").text


def test_reconcile_legacy_and_named_channel(service, monkeypatch):
    notify.configure(json.dumps([HOOK]))
    service()
    with SessionLocal() as db:
        before = db.query(Delivery).one()
    assert before.kind == "opened" and before.incident_id is not None
    assert "HTTP 503" in before.body and "started" in before.body and "test.example" in before.body
    assert "private" not in before.body
    with pytest.raises(ValueError, match="pending"):
        notify.configure("[]")
    with pytest.raises(ValueError, match="Duplicate"):
        notify.configure(json.dumps([HOOK, HOOK]))
    notify.configure(json.dumps([{**HOOK, "name": "on-call"}]))
    changed = {**HOOK, "name": "on-call", "url": "https://new.example/replacement"}
    notify.configure(json.dumps([changed]))
    with SessionLocal() as db:
        assert db.query(Channel).one().id == before.channel
        assert db.query(Delivery).one().id == before.id
    post = Mock()
    monkeypatch.setattr(httpx.Client, "post", post)
    assert notify.dispatch(stop=lambda: True) == 0
    post.assert_not_called()
    assert notify.dispatch() == 0
    assert post.call_args.args == (changed["url"],)
    service(200)
    notify.dispatch()
    text = post.call_args.kwargs["json"]["text"]
    assert "Closed" in text and "duration" in text
    notify.configure("[]")
    with SessionLocal() as db:
        assert db.query(Channel).count() == 0
        assert db.query(Delivery).count() == 2


def test_minimum_severity_and_cancel_escalation(service, monkeypatch):
    notify.configure(json.dumps([{**HOOK, "min_severity": "critical", "escalate_minutes": 1}]))
    send = Mock()
    monkeypatch.setattr(notify, "send", send)
    service(200, 2000)
    notify.dispatch()
    service(200)
    notify.dispatch()
    service()
    notify.dispatch()
    service(200)
    notify.dispatch()
    send.assert_not_called()
    with SessionLocal() as db:
        assert db.query(Delivery).filter_by(finished=False).count() == 0


def test_close_during_delivery(service, monkeypatch):
    notify.configure(json.dumps([{**HOOK, "repeat_minutes": 2}]))
    service()
    send = Mock(side_effect=lambda *_: service(200))
    monkeypatch.setattr(notify, "send", send)
    assert notify.dispatch() == 0
    send.side_effect = None
    assert notify.dispatch() == 0
    assert send.call_count == 2
    assert send.call_args.args[1].startswith("Closed")


def test_starttls(monkeypatch):
    transport = MagicMock()
    smtp = transport.return_value.__enter__.return_value
    monkeypatch.setattr(notify.smtplib, "SMTP", transport)
    notify.send(
        notify.Destination(
            kind="email",
            starttls=True,
            host="mx.example",
            port=587,
            sender="a@example.org",
            recipient="b@example.org",
            username="user",
            password="secret",
        ),
        "test",
    )
    transport.assert_called_once_with("mx.example", 587, timeout=8)
    assert [c[0] for c in smtp.method_calls] == ["starttls", "login", "send_message"]


def test_cli_all_destinations(service, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["notify", "--test"])
    assert notify.main() == 1
    destinations = [
        HOOK,
        {"kind": "email", "host": "smtp.example", "sender": "from@example.org", "recipient": "ops@example.org"},
        {"kind": "telegram", "token": "token", "chat_id": "room"},
    ]
    monkeypatch.setattr(sys, "argv", ["notify"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(destinations)))
    assert notify.main() == 0
    monkeypatch.setattr(sys, "argv", ["notify", "--test"])
    calls = Mock(side_effect=[notify.smtplib.SMTPResponseException(535, b"secret"), None, None])
    monkeypatch.setattr(notify, "send", calls)
    assert notify.main() == 1
    output = capsys.readouterr()
    assert "SMTP_535" in output.err and "secret" not in output.err
    assert calls.call_count == 3
    calls.side_effect = None
    assert notify.main() == 0
    for invalid in ({"kind": "telegram"}, {"kind": "email"}, {"kind": "webhook", "url": "http://example.org/"}):
        with pytest.raises(ValueError):
            notify.configure(json.dumps([invalid]))


def test_channels_do_not_block_each_other(service, monkeypatch):
    from threading import Event

    fast = Event()
    order = []
    notify.configure(json.dumps([HOOK, dict(HOOK, url="https://other.example/")]))

    def send(dest, body):
        if dest.url == URL:
            if not fast.wait(2):
                order.append("blocked")
            raise TimeoutError()
        order.append("fast")
        fast.set()

    monkeypatch.setattr(notify, "send", send)
    service()
    assert notify.dispatch() == 1
    assert order == ["fast"]


def test_upgraded_repeat_and_unsent_escalation(service, monkeypatch):
    notify.configure(
        json.dumps([dict(HOOK, repeat_minutes=30), dict(HOOK, url="https://escalate.example/", escalate_minutes=5)])
    )
    service()
    with SessionLocal.begin() as db:
        for d in db.query(Delivery):
            d.incident_id = None
            d.opened_at = None
            d.sent_at = 0
            d.kind = "reminder"
    service(200)
    sent = []
    monkeypatch.setattr(notify, "send", lambda dest, body: sent.append((dest.url, body.split()[0])))
    notify.dispatch()
    assert sent == [(URL, "Closed")]


def test_prune_failed(service, monkeypatch):
    from app.worker import cleanup

    notify.configure(json.dumps([HOOK]))
    service()
    with SessionLocal.begin() as db:
        row = db.query(Delivery).one()
        row.failed = True
        row.due = 0
    cleanup()
    with SessionLocal() as db:
        assert not db.query(Delivery).count()


def test_concurrent_delivery_claims(service, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    notify.configure(json.dumps([HOOK]))
    service()
    with SessionLocal() as db:
        ident = db.query(Delivery).one().id
    sender = Mock()
    monkeypatch.setattr(notify, "send", sender)
    ready = Barrier(8)

    def claim(_):
        ready.wait(timeout=10)
        return notify._deliver(ident)

    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(claim, range(8))) == [0] * 8
    sender.assert_called_once()
    notify.configure("[]")
    with SessionLocal() as db:
        row = db.get(Delivery, ident)
        assert row.finished and row.channel is None and row.original_channel is not None
