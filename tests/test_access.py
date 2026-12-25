"""Contract tests for identities, quotas and dashboard sessions."""

import time
from types import SimpleNamespace

import pyotp
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import event, func, select, update

from app import security
from app.config import settings
from app.database import SessionLocal, engine
from app.models import Audit, LoginSession

USERS = "/api/v1/admin/users"
LOGIN = "/api/v1/session"
READ = "/api/v1/overview"


@pytest.fixture(autouse=True)
def isolated_buckets(monkeypatch):
    monkeypatch.setattr(security, "requests", security.Counter())
    # Freeze this module's clock to avoid crossing a minute or OTP boundary in a test.
    now = time.time()
    monkeypatch.setattr(security, "time", SimpleNamespace(time=lambda: now))


def add(client, name="viewer", **options):
    result = client.post(USERS, json={"name": name, "role": "viewer", **options})
    assert result.status_code == 201
    assert result.headers["cache-control"] == "no-store"
    account = result.json()
    return account, {"X-API-Key": account["api_key"]}


def session(client, headers):
    response = client.post(LOGIN, headers=headers)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    credentials = response.json()
    return credentials, {"Authorization": "Bearer " + credentials["access_token"]}


def test_invalid_keys_and_public_requests_have_separate_buckets(client, monkeypatch, caplog):
    _, first = add(client)
    _, second = add(client, "second")
    monkeypatch.setattr(settings, "public_ids", [1])
    monkeypatch.setattr(settings, "public_rate_limit", 1)
    monkeypatch.setattr(settings, "rate_limit", 2)
    monkeypatch.setattr(settings, "failed_auth_limit", 1)
    before = security.failed_auth_total()
    wrong = {"X-API-Key": "expired-example"}
    assert client.get(READ, headers=wrong).status_code == 401
    blocked = client.get(READ, headers=wrong)
    assert blocked.status_code == 429 and 1 <= int(blocked.headers["retry-after"]) <= 60
    assert security.failed_auth_total() == before + 2
    assert "Authentication failed" in caplog.text and "expired-example" not in caplog.text
    assert client.get("/public/status").status_code == 200
    assert client.get("/public/status").status_code == 429
    assert client.get(READ, headers=first).status_code == 200
    _, bearer = session(client, first)
    assert client.get(READ, headers=bearer).status_code == 429
    assert client.get(READ, headers=second).status_code == 200


def test_two_factor_session_lifetime_and_logout(client, monkeypatch):
    monkeypatch.setattr(settings, "encryption_key", Fernet.generate_key().decode())
    user, headers = add(client, totp=True)
    assert client.post(LOGIN, headers=headers).status_code == 401
    assert client.post(LOGIN, headers={"X-API-Key": ""}).status_code == 401
    headers["X-OTP"] = pyotp.TOTP(user["totp_seed"]).at(int(security.time.time()))
    issued, auth = session(client, headers)
    assert issued["expires_at"] > time.time()
    assert client.post(LOGIN, headers=headers).status_code == 401
    assert client.get(READ, headers=headers).status_code == 401
    assert client.get("/api/v1/dashboard", headers=auth).status_code == 200
    assert client.get("/api/v1/report.csv", headers=auth).status_code == 200
    assert client.get(USERS, headers=auth).status_code == 403
    assert client.post("/api/v1/monitors", headers=auth, json={}).status_code == 403
    assert client.delete(LOGIN, headers=auth).status_code == 204
    assert client.get(READ, headers=auth).status_code == 401
    assert client.get(READ, headers={"Authorization": "Basic ignored"}).status_code == 401
    assert client.post(LOGIN).json() == {"access_token": None, "expires_at": None, "role": "admin"}


def test_expired_sessions_and_keys(client):
    expires = time.time() + 90
    account, key = add(client, expires_at=expires)
    token, auth = session(client, key)
    assert token["expires_at"] == pytest.approx(expires, abs=0.01, rel=0)
    with SessionLocal() as db:
        item = db.scalar(select(LoginSession))
        assert item.id == security.digest(token["access_token"])
        db.execute(update(LoginSession).values(expires_at=time.time() - 5))
        db.commit()
    assert client.get(READ, headers=auth).status_code == 401
    path = USERS + "/" + str(account["id"])
    assert client.patch(path, json={"expires_at": time.time() - 1}).status_code == 200
    assert client.get(READ, headers=key).status_code == 401
    assert client.patch(path, json={"expires_at": None}).status_code == 200
    assert client.get(READ, headers=key).status_code == 200


def test_admin_changes_invalidate_sessions(client):
    account, key = add(client)
    path = USERS + "/" + str(account["id"])
    _, auth = session(client, key)
    assert client.patch(path, json={"role": None}).status_code == 422
    assert client.patch(path, json={"role": "editor"}).json()["role"] == "editor"
    assert client.get(READ, headers=auth).status_code == 401
    issued, auth = session(client, key)
    assert issued["role"] == "editor"
    assert client.get(USERS, headers=auth).status_code == 403
    assert client.get("/api/v1/admin/deliveries", headers=auth).status_code == 403
    assert client.post("/api/v1/ai", headers=auth, json={}).status_code == 403
    rotation = client.post(path + "/rotate")
    assert rotation.status_code == 200
    assert client.get(READ, headers=auth).status_code == 401
    assert client.get(READ, headers=key).status_code == 401
    key = {"X-API-Key": rotation.json()["api_key"]}
    _, auth = session(client, key)
    assert client.delete(path).status_code == 200
    assert client.get(READ, headers=auth).status_code == 401
    assert client.delete(LOGIN, headers=auth).status_code == 401
    assert client.post(USERS, json={"name": "bootstrap", "role": "viewer"}).status_code == 409


def test_metric_ingest_excluded_from_audit(client):
    commits = []

    def committed(connection):
        commits.append(True)

    event.listen(engine, "commit", committed)
    try:
        mid = client.post("/api/v1/monitors", json={"name": "test", "target_url": "https://example.org/"}).json()["id"]
        path = f"/api/v1/monitors/{mid}/metrics"
        for _ in range(5):
            assert client.post(path, json={"latency_ms": 20, "status_code": 200}).status_code == 201
        assert len(commits) == 6
    finally:
        event.remove(engine, "commit", committed)
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Audit)) == 1
    assert client.get("/api/v1/admin/audit").json()[0]["action"] == "POST /api/v1/monitors"
