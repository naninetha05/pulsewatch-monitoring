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


def test_parallel_worker_leases(client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    ready = Barrier(8)

    def worker_claim(_):
        ready.wait(timeout=10)
        return worker.claim("monitor:1", 60)

    with ThreadPoolExecutor(8) as pool:
        owners = [token for token in pool.map(worker_claim, range(8)) if token]
    assert len(owners) == 1
    worker.release("monitor:1", "stale-owner")
    assert worker.claim("monitor:1", 60) is None
    worker.release("monitor:1", owners[0])
    assert worker.claim("monitor:1", 60)


def test_public_cache_revalidates_across_sessions(client, monkeypatch):
    from app.models import Monitor

    mid = client.post("/api/v1/monitors", json={"name": "before", "target_url": "https://example.org/"}).json()["id"]
    monkeypatch.setattr(settings, "public_ids", [mid])
    original = client.get("/public/status")
    with SessionLocal.begin() as db:
        db.get(Monitor, mid).name = "after"
    updated = client.get("/public/status", headers={"If-None-Match": original.headers["etag"]})
    assert updated.status_code == 200
    assert updated.json()["services"][0]["name"] == "after"
