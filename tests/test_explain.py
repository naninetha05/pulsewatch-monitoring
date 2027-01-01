import json

from cryptography.fernet import Fernet

from app import notify
from app.config import AlertRule, settings
from app.database import engine

ROOT = "/api/v1/monitors"


def add(client, name="shop", target="https://shop.example.org/"):
    return client.post(ROOT, json={"name": name, "target_url": target}).json()["id"]


def push(client, mid, codes):
    for code in codes:
        client.post(f"{ROOT}/{mid}/metrics", json=dict(status_code=code, latency_ms=20)).raise_for_status()


def test_replay(client, monkeypatch):
    mid = add(client)
    monkeypatch.setattr(settings, "public_ids", [mid])
    monkeypatch.setattr(settings, "alert_rules", {"shop": AlertRule(confirmations=2, recovery=2, episodes=3)})
    push(client, mid, [503, 200, 503, 200, 503, 503, 200, 200])
    before = client.get("/api/v1/events").json()
    url = f"{ROOT}/{mid}/replay"
    result = client.get(url).json()
    assert result["samples"] == 8 and result["opened"] == 1
    assert [r["kind"] for r in result["events"]] == [r["kind"] for r in reversed(before)]
    assert "Recurring" in before[-1]["explanation"] and "healthy" in before[0]["explanation"]
    assert client.get(url + "?confirmations=1&recovery=1").json()["opened"] == 3
    assert client.get(url + "?days=8").status_code == 422
    assert client.get("/api/v1/events").json() == before
    assert client.get("/api/v1/admin/deliveries").json() == []
    public = client.get("/public/status").json()["events"]
    assert public and "explanation" not in public[0] and "incident_id" not in public[0]


def test_group_replay(client, monkeypatch):
    a, b = add(client), add(client, "cart", "https://cart.example.org/")
    monkeypatch.setattr(settings, "alert_rules", {name: AlertRule(group="web") for name in ["shop", "cart"]})
    push(client, a, [503])
    push(client, b, [503])
    for mid in [a, b]:
        result = client.get(f"{ROOT}/{mid}/replay").json()
        assert result["opened"] == int(mid == b)


def test_delivery_log(client, monkeypatch):
    monkeypatch.setattr(settings, "encryption_key", Fernet.generate_key().decode())
    notify.configure(json.dumps([dict(kind="webhook", url="https://example.org/secret")]))
    push(client, add(client), [503, 503])
    monkeypatch.setattr(notify, "send", lambda *_: None)
    notify.dispatch()
    result = client.get("/api/v1/admin/deliveries").json()[0]
    assert [e["state"] for e in result["timeline"]] == ["claimed", "accepted"]
    assert "secret" not in str(result) and "delivery_key" not in result


def test_guidance_and_rehearsal(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path))
    mid = add(client)
    url = "/api/v1/admin/policy-preview/"
    assert client.get(url + str(mid)).json() == {"https://shop.example.org/": {"kind": "http"}}
    private = add(client, "private", "https://example.org/?token=secret")
    assert client.get(url + str(private)).status_code == 422
    if engine.dialect.name != "sqlite":
        return
    root = "/api/v1/admin/backups"
    name = client.post(root).json()["file"][:-3]
    add(client, "later")
    result = client.post(f"{root}/{name}/rehearse").json()
    assert result["monitors"] == 2 and len(client.get(ROOT).json()) == 3
    assert not list(tmp_path.glob("drill-*"))
