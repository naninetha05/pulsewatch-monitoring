"""Aggregate complete hours and scan only the partial boundary of the requested window."""

from datetime import timedelta

from sqlalchemy import case, func, select, union_all
from sqlalchemy.orm import Session

from app.models import Hourly, Metric, Monitor, utcnow


def aggregate(db: Session, days: int, ids: list[int]):
    if not ids:
        return {}
    start = utcnow() - timedelta(days=days)
    boundary = start.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    totals = select(
        Hourly.monitor_id.label("mid"),
        Hourly.samples.label("n"),
        Hourly.successful.label("ok"),
        Hourly.latency_sum.label("ms"),
    ).where(Hourly.monitor_id.in_(ids), Hourly.hour >= boundary)
    raw = (
        select(
            Metric.monitor_id,
            func.count(),
            func.sum(case((Metric.up.is_(True), 1), else_=0)),
            func.sum(Metric.latency_ms),
        )
        .where(Metric.maintenance.is_(False), Metric.recorded_at >= start)
        .group_by(Metric.monitor_id)
    )
    # Fallback for bulk-imported monitors with no materialized history.
    fallback = raw.where(
        Metric.recorded_at >= boundary,
        Metric.monitor_id.in_(
            select(Monitor.id).where(
                Monitor.id.in_(ids), ~select(Hourly.monitor_id).where(Hourly.monitor_id == Monitor.id).exists()
            )
        ),
    )
    parts = union_all(totals, raw.where(Metric.monitor_id.in_(ids), Metric.recorded_at < boundary), fallback).subquery()
    query = select(parts.c.mid, func.sum(parts.c.n), func.sum(parts.c.ok), func.sum(parts.c.ms)).group_by(parts.c.mid)
    return {
        mid: dict(samples=int(n), uptime=round(float(ok) * 100 / float(n), 3), latency=round(float(ms) / float(n), 1))
        for mid, n, ok, ms in db.execute(query)
    }


def series(db: Session, days: int):
    import json

    # Correlated, index-backed top 60 per monitor. One round trip on both supported engines.
    recent = (
        select(Metric.latency_ms.label("value"), Metric.up.label("success"))
        .where(
            Metric.monitor_id == Monitor.id,
            Metric.maintenance.is_(False),
            Metric.recorded_at >= utcnow() - timedelta(days=days),
        )
        .order_by(Metric.recorded_at.desc(), Metric.id.desc())
        .limit(60)
        .correlate(Monitor)
        .subquery()
    )
    collect = func.json_group_array if db.get_bind().dialect.name == "sqlite" else func.json_agg
    query = select(
        Monitor.id,
        select(collect(recent.c.value)).scalar_subquery(),
        select(collect(recent.c.success)).scalar_subquery(),
    )
    result = {}
    for mid, values, outcomes in db.execute(query):
        if isinstance(values, str):
            values = json.loads(values)
        if isinstance(outcomes, str):
            outcomes = json.loads(outcomes)
        result[mid] = (
            [round(v, 2) for v in reversed(values or [])],
            [i for i, ok in enumerate(reversed(outcomes or [])) if not ok],
        )
    return result
