import time

import pytest
from cryptography.fernet import Fernet

from app import models, notify, subscriptions
from app.config import settings
from app.database import SessionLocal
from app.http_pool import Transport
from app.probes import Policy, run


def test_management(client):
    api = "/api/v1/"
    path = api + "admin/monitor-config"
    payload = [
        dict(name=i, target_url="https://example.org/", tags=["shop"], group_name="Ops", probe_kind="websocket")
        for i in ["A", "B"]
    ]
    assert client.post(path, json=payload).json() == {"created": 2}
    assert client.post(path, json=[dict(payload[0], name="C"), payload[0]]).status_code == 409
    assert len(client.get(path).json()) == 2
    assert client.post(api + "monitor-batch", json={"ids": [1, 999], "enabled": False}).status_code == 404
    assert client.get(path).json()[0]["enabled"]
    assert client.post(api + "monitor-batch", json={"ids": [1, 2], "enabled": False, "tags": ["test"]}).json() == {
        "updated": 2
    }
    assert all(m["tags"] == ["test"] and not m["enabled"] for m in client.get(path).json())
    now = time.time()
    body = dict(start=now + 30, end=now + 300, note="upgrade", repeat_days=7, occurrences=3)
    assert client.post(api + "monitors/1/maintenance", json=body).is_success
    assert len(client.get(api + "maintenance").json()) == 3


def test_subscriptions(client, monkeypatch):
    monkeypatch.setattr(settings, "encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "subscription_channel", "mail")
    monkeypatch.setattr(settings, "public_ids", [1])
    out = []
    monkeypatch.setattr(notify, "send", lambda d, t: out.append((d.recipient, t)))
    root = "/api/v1/admin/channels"
    d = dict(
        kind="email",
        host="smtp.example.org",
        name="mail",
        sender="x@example.org",
        recipient="ops@example.org",
        password="private",
    )
    result = client.post(root, json=d)
    assert result.is_success and "private" not in result.text
    assert client.put(root + "/1", json=d).is_success
    assert client.delete(root + "/1").status_code == 409
    for name in ["store", "hidden"]:
        client.post("/api/v1/monitors", json=dict(name=name, target_url="https://example.org"))
    body = {"address": "new@example.org", "action": "subscribe"}
    assert client.post("/subscriptions", json=body).is_success
    assert client.post("/subscriptions", json=dict(body, code="bad")).status_code == 422
    body["code"] = out[0][1].split()[-1]
    assert client.post("/subscriptions", json=body).is_success
    assert client.post("/subscriptions", json=body).status_code == 422
    with SessionLocal.begin() as db:
        for mid in [1, 2]:
            db.add(models.Event(monitor_id=mid, kind="opened", severity="critical"))
    subscriptions.deliver()
    subscriptions.deliver()
    assert len(out) == 2 and out[1][0] == body["address"] and "store" in out[1][1] and "hidden" not in out[1][1]
    monkeypatch.setattr(subscriptions, "_limit", lambda *a: None)
    body.update(action="unsubscribe", code="")
    client.post("/subscriptions", json=body)
    body["code"] = out[-1][1].split()[-1]
    assert client.post("/subscriptions", json=body).is_success
    with SessionLocal() as db:
        assert not db.query(models.Subscriber).count()
    monkeypatch.setattr(settings, "subscription_channel", "")
    assert client.delete(root + "/1").is_success


def test_new_checks():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/ws":
                import base64
                import hashlib

                key = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
                self.send_response(101)
                self.send_header("Upgrade", "websocket")
                self.send_header("Connection", "Upgrade")
                self.send_header(
                    "Sec-WebSocket-Accept",
                    base64.b64encode(hashlib.sha1(key.encode(), usedforsecurity=False).digest()).decode(),
                )
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"State":{"Running":true},"data":[{"ok":true}]}')

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        try:
            assert run(url + "/containers/checkout/json", Policy(kind="docker")).outcome == "up"
            assert run(url + "/ws", Policy(kind="websocket")).outcome == "up"
            assert run(url, Policy(kind="websocket")).outcome == "down"
            assert run(url, Policy(json_path_equals={"$.data[0].ok": True})).outcome == "up"
            assert run(url, Policy(json_path_equals={"$.data[0].ok": 1})).outcome == "down"
            assert run("http://test.invalid/", Policy(proxy=url)).outcome == "up"
            Transport("socks5://localhost:1080").close()
            with pytest.raises(ValueError):
                Policy(json_path_equals={"$.data[*]": 1})
        finally:
            server.shutdown()


def test_socks_check():
    import socketserver
    import threading

    class Proxy(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(4)
            assert self.rfile.read(3) == bytes([5, 1, 0])
            self.wfile.write(bytes([5, 0]))
            assert self.rfile.read(4) == bytes([5, 1, 0, 3])
            assert self.rfile.read(self.rfile.read(1)[0]) == b"test.invalid"
            assert self.rfile.read(2) == bytes([0, 80])
            self.wfile.write(bytes([5, 0, 0, 1, 127, 0, 0, 1, 0, 80]))
            assert self.rfile.readline().startswith(b"GET / ")
            while self.rfile.readline().strip():
                pass
            self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")

    with socketserver.TCPServer(("127.0.0.1", 0), Proxy) as server:
        threading.Thread(target=server.handle_request, daemon=True).start()
        proxy = f"socks5://127.0.0.1:{server.server_address[1]}"
        assert run("http://test.invalid/", Policy(proxy=proxy)).outcome == "up"
