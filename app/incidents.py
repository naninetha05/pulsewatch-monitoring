"""Shared ingestion path for scheduled and external samples."""

import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, true, update
from sqlalchemy.orm import Session

from app.config import AlertRule, settings
from app.database import SessionLocal
from app.models import Alert, Audit, Delivery, Hourly, LoginSession, Maintenance, Metric, Monitor, utcnow
from app.notify import transition


def ingest(db: Session, monitor: Monitor, payload):
    from app import models

    monitor_id = monitor.id
    up = 200 <= payload.status_code < 300 if payload.outcome == "unknown" else payload.outcome in {"up", "warning"}
    return record(db, monitor, models.Metric(monitor_id=monitor_id, up=up, **payload.model_dump()))


def severity(row: Metric, threshold: float | None = None) -> str | None:
    if not row.up:
        return "critical"
    if row.outcome == "warning" or row.latency_ms > (threshold or settings.alert_latency_ms):
        return "warning"
    return None


def change(db: Session, monitor: Monitor, level: str | None, reason: str):
    active = list(db.scalars(select(Alert).filter_by(monitor_id=monitor.id, resolved=False).order_by(Alert.id)))
    message = f"{monitor.name} {level or 'recovered'}: {reason}"[:500]
    monitor.decision = message if level else "Healthy"
    found = False
    for alert in active:
        if not found and level:
            if level != alert.severity:
                alert.severity = level
                transition(db, monitor, "escalated" if level == "critical" else "downgraded", level, alert.id, reason)
            alert.message = message
            found = True
        else:
            alert.resolved = True
            transition(db, monitor, "closed", alert.severity, incident_id=alert.id, reason=reason)
    if level and not found:
        alert = Alert(monitor_id=monitor.id, severity=level, message=message)
        db.add(alert)
        db.flush()
        transition(db, monitor, "opened", level, incident_id=alert.id, reason=reason)


def rollup(db: Session, m: Metric):
    hour = (m.recorded_at.astimezone(timezone.utc) if m.recorded_at.tzinfo else m.recorded_at).replace(
        minute=0, second=0, microsecond=0
    )
    bucket = db.get(Hourly, (m.monitor_id, hour))
    if bucket is None:
        bucket = Hourly(monitor_id=m.monitor_id, hour=hour, samples=0, successful=0, latency_sum=0)
        db.add(bucket)
    bucket.samples += 1
    bucket.successful += int(m.up)
    bucket.latency_sum += m.latency_ms


def record(db: Session, monitor: Monitor, metric: Metric) -> Metric:
    # Lock the monitor before evaluating a streak or updating a shared rollup.
    db.execute(update(Monitor).where(Monitor.id == monitor.id).values(enabled=Monitor.enabled))
    db.refresh(monitor)
    now = time.time()
    metric.maintenance = (
        db.scalar(
            select(Maintenance.id).where(
                Maintenance.monitor_id == monitor.id, Maintenance.start <= now, Maintenance.end > now
            )
        )
        is not None
    )
    db.add(metric)
    db.flush()
    if not metric.maintenance:
        rollup(db, metric)
        if monitor.enabled:
            evaluate(db, monitor, metric)
    db.commit()
    return metric


def pattern(db: Session, monitor: Monitor, metric: Metric, rule: AlertRule) -> str | None:
    """Match down events by probe type and status. Count each outage once."""
    if not (rule.group or rule.episodes):
        return None
    cutoff = metric.recorded_at - timedelta(seconds=rule.window_seconds)
    same = select(Metric.recorded_at).where(
        Metric.recorded_at >= cutoff,
        Metric.recorded_at <= metric.recorded_at,
        Metric.maintenance.is_(False),
        Metric.up.is_(False),
        Metric.check_kind == metric.check_kind,
        Metric.status_code == metric.status_code,
    )
    failure = f"{metric.check_kind} failure ({metric.status_code})"
    correlated = False
    if rule.group:
        # Serialize group reads until commit, including simultaneous first failures.
        if db.get_bind().dialect.name == "postgresql":
            db.execute(select(func.pg_advisory_xact_lock(func.hashtext(rule.group))))
        peers = [name for name, other in settings.alert_rules.items() if other.group == rule.group]
        peer = same.join(Monitor).where(
            Monitor.name.in_(peers), Monitor.enabled.is_(True), Monitor.target_url != monitor.target_url
        )
        correlated = db.scalar(peer.limit(1)) is not None
    if rule.episodes:
        from sqlalchemy.orm import aliased

        prev = aliased(Metric)
        previous_up = (
            select(prev.up)
            .where(prev.monitor_id == monitor.id, prev.id < Metric.id, prev.maintenance.is_(False))
            .order_by(prev.id.desc())
            .limit(1)
            .scalar_subquery()
        )
        starts = (
            same.where(Metric.monitor_id == monitor.id, previous_up.is_not(False))
            .order_by(Metric.recorded_at.desc(), Metric.id.desc())
            .limit(rule.episodes)
        )
        times = db.scalars(starts).all()
        if len(times) == rule.episodes:
            # SQLite returns naive UTC. Bound the timeline to fit the 500-character incident field.
            recent = reversed(times[:10])
            timeline = ", ".join(
                t.replace(tzinfo=t.tzinfo or timezone.utc).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                for t in recent
            )
            label = "Latest 10 starts" if len(times) > 10 else "Starts"
            return f"Recurring {failure}: {rule.episodes} outages in {rule.window_seconds}s. {label} (UTC): {timeline}"
    return f"Correlated {failure} within {rule.window_seconds}s" if correlated else None


def evaluate(db: Session, monitor: Monitor, metric: Metric):
    rule = settings.alert_rules.get(monitor.name, AlertRule())
    streak = rule.confirmations or settings.confirmations
    recovery = rule.recovery or settings.recovery_confirmations
    size = max(
        streak,
        recovery,
        settings.failure_window if settings.failure_threshold else 0,
    )
    rows = [
        metric,
        *db.scalars(
            select(Metric)
            .where(Metric.monitor_id == monitor.id, Metric.id < metric.id, Metric.maintenance.is_(False))
            .order_by(Metric.id.desc())
            .limit(size - 1)
        ),
    ]
    level, reason = decide(rows, monitor.slow_ms, rule, lambda: pattern(db, monitor, metric, rule))
    if level == "hold":
        monitor.decision = reason
    else:
        change(db, monitor, level, reason)


def decide(
    rows: list[Metric], slow_ms: float | None, rule: AlertRule, match_pattern: Callable[[], str | None]
) -> tuple[str | None, str]:
    """Newest sample first. A hold keeps the current incident state unchanged."""
    streak = rule.confirmations or settings.confirmations
    recovery = rule.recovery or settings.recovery_confirmations
    metric = rows[0]
    levels = [severity(row, slow_ms) for row in rows]
    if levels[0] is None:
        ok = max(recovery, 2 if settings.failure_threshold else 1)
        good = next((i for i, x in enumerate(levels) if x), len(rows))
        if good < ok:
            return "hold", f"{good} of {ok} healthy checks"
        return None, (
            f"Recovery confirmed after {ok} healthy check(s). "
            f"Latest {metric.check_kind}: {metric.status_code}, {metric.latency_ms:.0f} ms"
        )
    consecutive = len(rows) >= streak and all(levels[:streak])
    window = settings.failure_window
    ratio = (
        settings.failure_threshold
        and len(rows) >= window
        and sum(bool(x) for x in levels[:window]) >= settings.failure_threshold
    )
    if not metric.up and (rule.episodes or (rule.group and not consecutive and not ratio)):
        match = match_pattern()
        if match:
            return "critical", match
    if not consecutive and not ratio:
        count = next((i for i, x in enumerate(levels) if not x), len(rows))
        decision = f"{count} of {streak} consecutive problems"
        if settings.failure_threshold:
            decision += f" · {sum(bool(x) for x in levels[:window])}/{settings.failure_threshold} in last {window}"
        return "hold", decision
    recent = levels[: streak if consecutive else window]
    worst = "critical" if "critical" in recent else "warning"
    cause = rows[recent.index(worst)]
    reason = cause.reason or (
        f"HTTP {cause.status_code}" if not cause.up else f"slow response {cause.latency_ms:.0f} ms"
    )
    if cause.up and cause.outcome != "warning":
        reason = f"slow response {cause.latency_ms:.0f} ms"
    elif not cause.status_code and not cause.reason:
        reason = "connection failed"
    basis = (
        f"{streak} consecutive problems"
        if consecutive
        else f"{sum(bool(x) for x in levels[:window])} problems in {window} samples"
    )
    return worst, f"{basis}: {reason}"


def stale_ids(db: Session, target: list[int] | None = None) -> list[int]:
    last = (
        select(Metric.recorded_at)
        .where(Metric.monitor_id == Monitor.id)
        .order_by(Metric.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    now = utcnow()
    active = select(Maintenance.monitor_id).where(
        Maintenance.start <= now.timestamp(), Maintenance.end > now.timestamp()
    )
    rows = db.execute(
        select(
            Monitor.id, Monitor.interval_seconds, Monitor.created_at, last, Monitor.probe_kind, Monitor.grace_seconds
        ).where(
            Monitor.enabled.is_(True),
            Monitor.id.not_in(active),
            Monitor.id.in_(target) if target is not None else true(),
        )
    )
    result = []
    for mid, interval, created, recorded, kind, grace in rows:
        stamp = recorded or created
        if not stamp.tzinfo:
            stamp = stamp.replace(tzinfo=timezone.utc)
        stale_after = max(3 * interval, interval + (grace or 0)) if kind == "heartbeat" else 3 * interval
        if (now - stamp).total_seconds() >= stale_after:
            result.append(mid)
    return result


def mark_stale():
    with SessionLocal() as db:
        ids = stale_ids(db)
        for start in range(0, len(ids), 200):
            batch = ids[start : start + 200]
            db.execute(update(Monitor).where(Monitor.id.in_(batch)).values(enabled=Monitor.enabled))
            missing = stale_ids(db, batch)
            active = select(Alert.id).where(Alert.monitor_id == Monitor.id, Alert.resolved.is_(False))
            for monitor in db.scalars(select(Monitor).where(Monitor.id.in_(missing), ~active.exists())):
                change(db, monitor, "warning", "no samples for three intervals")
            db.commit()


def retention_rules(cutoff: datetime):
    from app.models import Event, RequestCounter

    now = utcnow()
    return [
        (Metric, (Metric.monitor_id.in_(select(Monitor.id))) & (Metric.recorded_at < cutoff)),
        (Event, Event.created_at < cutoff),
        (Audit, Audit.created_at < now - timedelta(days=settings.audit_retention_days)),
        (Alert, Alert.resolved.is_(True) & (Alert.created_at < cutoff)),
        (LoginSession, LoginSession.expires_at < now.timestamp()),
        (Delivery, (Delivery.finished.is_(True) | Delivery.failed.is_(True)) & (Delivery.due < cutoff.timestamp())),
        (Hourly, Hourly.hour < cutoff),
        (RequestCounter, (RequestCounter.minute >= 0) & (RequestCounter.minute < int(now.timestamp() // 60) - 1)),
    ]
