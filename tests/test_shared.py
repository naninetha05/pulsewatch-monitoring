from app import security, worker
from app.config import settings
from app.database import SessionLocal
from app.models import RequestCounter


def test_replica_limits(client, monkeypatch):
    monkeypatch.setattr(settings, "shared_limits", True)
    monkeypatch.setattr(settings, "failed_auth_limit", 1)
    monkeypatch.setattr(settings, "public_rate_limit", 1)
    for code in (401, 429):
        assert client.get("/api/v1/overview", headers={"X-API-Key": "bad"}).status_code == code
        security.requests.clear()
    assert security.failed_auth_total() == 2
    assert client.get("/public/status").status_code == 404
    security.requests.clear()
    assert client.get("/public/status").status_code == 429
    with SessionLocal.begin() as db:
        db.add(RequestCounter(bucket="expired", minute=1, hits=1))
    assert worker.cleanup(True)["request_counters"] == 1
    assert worker.cleanup(True)["request_counters"] == 1
    worker.cleanup()
    assert worker.cleanup(True)["request_counters"] == 0
    assert security.failed_auth_total() == 2
