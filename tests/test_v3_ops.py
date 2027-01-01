import sqlite3
from contextlib import closing
from unittest.mock import Mock
from xml.etree import ElementTree

import httpx
import pytest

from app import notify
from app.config import StatusPage, settings
from app.database import engine


def test_domain_and_feed(client, monkeypatch):
    api = "/api/v1/monitors"
    mid = client.post(api, json={"name": "A & B", "target_url": "https://private.example/"}).json()["id"]
    client.post(f"{api}/{mid}/metrics", json={"status_code": 503, "latency_ms": 1})
    page = StatusPage(brand="A & B", ids=[mid], domain="status.example.org")
    monkeypatch.setattr(settings, "public_pages", {"shop": page})
    host = {"Host": page.domain}
    assert client.get("/", headers=host, follow_redirects=False).headers["location"] == "/status/shop"
    assert client.get("/status/shop", headers=host).is_success
    assert client.get("/public/status/other", headers=host).status_code == 404
    assert client.get(api, headers=host).status_code == 404
    feed = client.get("/feeds/shop", headers=host)
    assert ElementTree.fromstring(feed.content).findtext("channel/title") == "A & B"
    assert "private.example" not in feed.text


@pytest.mark.skipif(engine.dialect.name != "sqlite", reason="SQLite online backup")
def test_backup(client, monkeypatch, tmp_path):
    route = "/api/v1/admin/backups"
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path))
    api = "/api/v1/monitors"
    client.post(api, json={"name": "Before", "target_url": "https://example.org"})
    result = client.post(route)
    assert result.is_success, result.text
    name = client.get(route).json()[0]
    client.post(api, json={"name": "After", "target_url": "https://example.org"})
    restored = client.post(f"{route}/{name}/restore").json()["file"]
    with closing(sqlite3.connect(tmp_path / restored)) as db:
        assert db.execute("SELECT name FROM monitors").fetchall() == [("Before",)]
    assert len(client.get(api).json()) == 2
    assert client.post(route + "/invalid/restore").status_code == 404


def test_integrations(monkeypatch):
    post = Mock()
    monkeypatch.setattr(httpx.Client, "post", post)
    notify.send(notify.Destination(kind="teams", url="https://teams.example/"), "down")
    assert post.call_args.kwargs["json"]["attachments"][0]["content"]["body"][0]["text"] == "down"
    route = notify.Destination(kind="pagerduty", name="ops", token="private")
    route._incident = "case"
    notify.send(route, "down")
    assert post.call_args.kwargs["json"]["event_action"] == "trigger"
    route._action = "resolve"
    notify.send(route, "up")
    assert post.call_args.kwargs["json"] == {"routing_key": "private", "event_action": "resolve", "dedup_key": "case"}
