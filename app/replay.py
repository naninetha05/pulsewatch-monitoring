"""Read-only incident replay. Uses the worker decision function without ingestion or delivery."""

from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import AlertRule, settings
from app.database import get_db
from app.incidents import decide
from app.models import Metric, Monitor, utcnow
from app.routers.monitors import _get_monitor
from app.security import require_api_key

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)])
LIMIT = 60000


@router.get("/monitors/{mid}/replay")
def replay(
    mid: int,
    days: int = Query(7, ge=1, le=7),
    confirmations: int | None = Query(None, ge=1, le=10),
    recovery: int | None = Query(None, ge=1, le=10),
    episodes: int | None = Query(None, ge=2, le=100),
    window_seconds: int | None = Query(None, ge=10, le=86400),
    db: Session = Depends(get_db),
) -> dict:
    monitor = _get_monitor(db, mid)
    base = settings.alert_rules.get(monitor.name, AlertRule())
    changes = dict(confirmations=confirmations, recovery=recovery, episodes=episodes, window_seconds=window_seconds)
    rule = base.model_copy(update={k: v for k, v in changes.items() if v is not None})
    ids = [mid]
    if rule.group:
        peers = [name for name, r in settings.alert_rules.items() if r.group == rule.group]
        ids.extend(
            db.scalars(
                select(Monitor.id).where(
                    Monitor.enabled.is_(True), Monitor.name.in_(peers), Monitor.target_url != monitor.target_url
                )
            )
        )
    end = utcnow()
    start = end - timedelta(days=days)
    # One day of pre-roll for episode, correlation and streak context.
    stmt = (
        select(Metric)
        .where(
            Metric.monitor_id.in_(ids),
            Metric.maintenance.is_(False),
            Metric.recorded_at >= start - timedelta(days=1),
            Metric.recorded_at <= end,
        )
        .order_by(Metric.id)
        .limit(LIMIT + 1)
    )
    history: deque[Metric] = deque(
        maxlen=max(
            rule.confirmations or settings.confirmations,
            rule.recovery or settings.recovery_confirmations,
            settings.failure_window if settings.failure_threshold else 2,
            2,
        )
    )
    starts: dict[tuple[str, int], deque[datetime]] = defaultdict(lambda: deque(maxlen=rule.episodes or 1))
    peers_seen: dict[tuple[str, int], datetime] = {}
    active = None
    actions = []
    count = 0
    for number, row in enumerate(db.scalars(stmt.execution_options(yield_per=500)), 1):
        if number > LIMIT:
            raise HTTPException(422, "Too many samples. Select a shorter period.")
        now = row.recorded_at.replace(tzinfo=row.recorded_at.tzinfo or timezone.utc)
        key = (row.check_kind, row.status_code)
        if row.monitor_id != mid:
            if not row.up:
                peers_seen[key] = now
            continue
        if not row.up and (not history or history[0].up):
            starts[key].append(now)
        history.appendleft(row)
        cutoff = now - timedelta(seconds=rule.window_seconds)
        match = None
        if rule.episodes and len(starts[key]) == rule.episodes and starts[key][0] >= cutoff:
            match = f"Recurring {key[0]} {key[1]}: {rule.episodes} outages within {rule.window_seconds}s"
        elif key in peers_seen and cutoff <= peers_seen[key] <= now:
            match = f"Correlated {key[0]} {key[1]} within {rule.window_seconds}s"

        def matched(value: str | None = match) -> str | None:
            return value

        level, reason = decide(list(history), monitor.slow_ms, rule, matched)
        count += int(now >= start)
        if level == "hold" or active == level:
            continue
        kind = (
            "closed" if not level else "opened" if not active else "escalated" if level == "critical" else "downgraded"
        )
        if now >= start:
            actions.append(dict(at=now, kind=kind, severity=level or active, reason=reason))
        active = level
    return dict(
        samples=count,
        opened=sum(a["kind"] == "opened" for a in actions),
        transitions=len(actions),
        events=actions[-100:],
        active=active,
        days=days,
        confirmations=rule.confirmations or settings.confirmations,
        recovery=max(rule.recovery or settings.recovery_confirmations, 2 if settings.failure_threshold else 1),
        episodes=rule.episodes,
        window_seconds=rule.window_seconds,
        group=rule.group,
        ratio=[settings.failure_threshold, settings.failure_window] if settings.failure_threshold else None,
    )
