import time
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app import worker
from app.config import AlertRule, settings
from app.database import SessionLocal
from app.models import Alert, Lease, Metric, Monitor, utcnow
from app.routers.monitors import ingest_metric
from app.schemas import MetricIn


def add(db, name):
    m = Monitor(name=name, target_url=f"https://{name}.example.org/", interval_seconds=60)
    db.add(m)
    db.commit()
    db.refresh(m)
    return m


def sample(db, m, code=503):
    ingest_metric(m.id, MetricIn(status_code=code, latency_ms=20), db)
    return db.scalar(select(Alert.id).filter_by(monitor_id=m.id, resolved=False))


def test_blips(client, monkeypatch):
    monkeypatch.setattr(settings, "alert_rules", {"shop": AlertRule(confirmations=5, episodes=3, recovery=2)})
    with SessionLocal() as db:
        m = add(db, "shop")
        for code in [503, 503, 200, 502, 200, 503, 200]:
            assert not sample(db, m, code)
        assert len(db.scalars(select(Metric)).all()) == 7
        a = sample(db, m)
        assert a and sample(db, m, 200) == a
        assert not sample(db, m, 200)


def test_peers(client, monkeypatch):
    monkeypatch.setattr(settings, "alert_rules", {n: AlertRule(group="shop", episodes=2) for n in ["a", "b", "c"]})
    with SessionLocal() as db:
        a, b, c, d = [add(db, n) for n in "abcd"]
        assert not sample(db, a)
        db.execute(update(Metric).values(recorded_at=utcnow() - timedelta(hours=2)))
        assert not sample(db, a, 200)
        assert not sample(db, a)
        assert not sample(db, d)
        assert not sample(db, b, 502)
        assert sample(db, c)


def test_retry(client, monkeypatch):
    monkeypatch.setattr(settings, "alert_rules", {"shop": AlertRule(retry_seconds=15, confirmations=3)})
    monkeypatch.setattr(worker, "probe", lambda url: MetricIn(status_code=503, latency_ms=1))
    with SessionLocal() as db:
        m = add(db, "shop")
        for delay in [15, 60, 60]:
            db.execute(update(Lease).values(until=0))
            db.commit()
            assert worker.perform(m, None)
            assert db.scalar(select(Lease.until)) - time.time() == pytest.approx(delay, abs=3)
            assert not worker.perform(m, None)
        assert db.scalar(select(Alert.id))


def test_watch(client, monkeypatch):
    monkeypatch.setattr(settings, "require_worker", True)
    assert client.get("/ready").status_code == 503
    worker.heartbeat("other:1")
    assert client.get("/ready").status_code == 200
    with pytest.raises(ValueError):
        AlertRule(retry_seconds=1)
