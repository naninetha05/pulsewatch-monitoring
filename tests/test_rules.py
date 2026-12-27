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


@pytest.mark.parametrize("threshold", [3, 12])
def test_outage_timeline(client, monkeypatch, threshold):
    from app.incidents import record
    from app.models import Channel, Delivery

    rule = AlertRule(episodes=threshold, window_seconds=3600, confirmations=5)
    monkeypatch.setattr(settings, "alert_rules", {"shop": rule})
    with SessionLocal() as db:
        m = add(db, "shop")
        db.add(Channel(encrypted="unused"))
        base = utcnow().replace(hour=23, minute=59, second=0, microsecond=0)

        def push(seconds, code):
            record(
                db,
                m,
                Metric(
                    monitor_id=m.id,
                    recorded_at=base + timedelta(seconds=seconds),
                    status_code=code,
                    up=code == 200,
                    latency_ms=20,
                ),
            )

        # The opening sample is out of range. Its in-window retry is not a new episode.
        push(-3601, 503)
        push(-3599, 503)
        push(-3500, 200)
        push(-100, 502)
        push(-90, 200)
        for i in range(threshold - 1):
            push(i * 60, 503)
            push(i * 60 + 15, 200)
        assert db.scalar(select(Alert)) is None
        push(3600, 503)
        alert = db.scalars(select(Alert)).one()
        delivery = db.scalars(select(Delivery)).one()
        times = [base + timedelta(minutes=i) for i in range(threshold - 1)] + [base + timedelta(hours=1)]
        expected = ", ".join(t.strftime("%Y-%m-%d %H:%M:%S") for t in times[-10:])
        assert f"{threshold} outages in 3600s" in delivery.body
        assert delivery.body.endswith("(UTC): " + expected)
        assert alert.message.endswith(expected)
        assert ("Latest 10" in delivery.body) == (threshold > 10)
        assert delivery.kind == "opened"
        push(3610, 200)
        db.refresh(alert)
        assert alert.resolved
