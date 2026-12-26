"""Run operator-approved probes and dispatch notifications."""

import argparse
import logging
import os
import secrets
import signal
import socket
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import FrameType
from typing import cast

from pydantic import HttpUrl, TypeAdapter
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import CursorResult

from app.config import settings
from app.database import SessionLocal, engine, require_schema
from app.incidents import mark_stale, retention_rules
from app.models import Lease, Maintenance, Metric, Monitor, WorkerState, utcnow
from app.notify import ChannelQueue, dispatch
from app.probes import Policy, run
from app.routers.monitors import ingest_metric
from app.schemas import MetricIn

log = logging.getLogger("pulsewatch.worker")
VERSION = "2.2.0"


def approved_url(value: str) -> str:
    url = HttpUrl(value)
    if url.username or url.password or url.fragment is not None:
        raise ValueError("Use an HTTP(S) URL without credentials or fragments")
    return str(url)


def probe(url: str) -> MetricIn:
    return run(url, Policy())


def claim(key: str, seconds: int) -> str | None:
    """Acquire an expired lease atomically, without raising for an active lease."""
    token = secrets.token_hex(16)
    now = time.time()
    insert = sqlite_insert if engine.dialect.name == "sqlite" else postgresql_insert
    stmt = (
        insert(Lease)
        .values(key=key, token=token, until=now + seconds)
        .on_conflict_do_update(
            index_elements=[Lease.key], set_={"token": token, "until": now + seconds}, where=Lease.until <= now
        )
        .returning(Lease.token)
    )
    with SessionLocal.begin() as db:
        return db.scalar(stmt)


def release(key: str, token: str) -> None:
    """Only the current owner may release a lease."""
    with SessionLocal.begin() as db:
        db.execute(delete(Lease).where(Lease.key == key, Lease.token == token))


def age(timestamp: datetime) -> float:
    # SQLite returns naive UTC. PostgreSQL may use any aware session offset.
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return (utcnow() - timestamp).total_seconds()


def perform(m: Monitor, policy: Policy | None, stopping: threading.Event | None = None) -> int:
    if stopping and stopping.is_set():
        return 0
    key = f"monitor:{m.id}"
    with SessionLocal() as db:
        now = time.time()
        if db.scalar(
            select(Maintenance.id).where(
                Maintenance.monitor_id == m.id, Maintenance.start <= now, Maintenance.end > now
            )
        ):
            return 0
    token = claim(key, 120)
    if not token:
        return 0
    try:
        return _perform_claimed(m, policy, key, token)
    except Exception:
        # Preserve the original error and never shorten a replacement owner's lease.
        with SessionLocal.begin() as db:
            db.execute(
                update(Lease)
                .where(Lease.key == key, Lease.token == token)
                .values(until=time.time() + m.interval_seconds)
            )
        raise
    finally:
        if stopping and stopping.is_set():
            release(key, token)


def _perform_claimed(m: Monitor, policy: Policy | None, key: str, token: str) -> int:
    heartbeat = policy is not None and policy.kind == "heartbeat"
    sample = None if heartbeat else (run(m.target_url, policy) if policy else probe(m.target_url))
    with SessionLocal() as db:
        owned = db.execute(
            update(Lease).where(Lease.key == key, Lease.token == token).values(until=time.time() + m.interval_seconds)
        )
        if not cast(CursorResult, owned).rowcount:
            return 0
        current = db.get(Monitor, m.id, with_for_update=True)
        now = time.time()
        if (
            not current
            or not current.enabled
            or current.created_at != m.created_at
            or current.target_url != m.target_url
            or db.scalar(
                select(Maintenance.id).where(
                    Maintenance.monitor_id == m.id, Maintenance.start <= now, Maintenance.end > now
                )
            )
        ):
            db.commit()
            return 0
        if sample is None:
            last = (
                db.scalar(
                    select(Metric.recorded_at)
                    .where(Metric.monitor_id == m.id, Metric.up.is_(True), Metric.maintenance.is_(False))
                    .order_by(Metric.id.desc())
                    .limit(1)
                )
                or current.created_at
            )
            seconds = age(last)
            if seconds < current.interval_seconds * 2:
                db.commit()
                return 0
            sample = MetricIn(
                status_code=0,
                latency_ms=0,
                outcome="down",
                check_kind="heartbeat",
                reason=f"No heartbeat for {seconds:.0f} seconds",
            )
        rule = settings.alert_rules.get(current.name)
        if rule and rule.retry_seconds and not heartbeat and rule.retry_seconds < current.interval_seconds:
            down = not (200 <= sample.status_code < 300) if sample.outcome == "unknown" else sample.outcome == "down"
            if down:
                previous = db.scalar(
                    select(Metric.up)
                    .where(Metric.monitor_id == m.id, Metric.maintenance.is_(False))
                    .order_by(Metric.id.desc())
                    .limit(1)
                )
                if previous is not False:
                    db.execute(
                        update(Lease)
                        .where(Lease.key == key, Lease.token == token)
                        .values(until=now + rule.retry_seconds)
                    )
        ingest_metric(m.id, sample, db)
        return 1


def due(approved: set[str]) -> list[Monitor]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(Monitor)
                .outerjoin(Lease, Lease.key == "monitor:" + Monitor.id.cast(Lease.key.type))
                .where(
                    Monitor.enabled.is_(True),
                    Monitor.target_url.in_(approved),
                    (Lease.until.is_(None)) | (Lease.until <= time.time()),
                )
                .order_by(Lease.until.asc().nulls_first(), Monitor.id)
            )
        )


def cleanup(preview: bool = False) -> dict[str, int]:
    from sqlalchemy import func

    from app.models import bump_status

    cutoff = (utcnow() - timedelta(days=settings.retention_days)).replace(minute=0, second=0, microsecond=0)
    with SessionLocal() as db:
        counts = {}
        for model, condition in retention_rules(cutoff):
            if preview:
                counts[model.__tablename__] = db.scalar(select(func.count()).select_from(model).where(condition)) or 0
            else:
                db.execute(delete(model).where(condition))
        if not preview:
            bump_status(db)
            db.commit()
        return counts


def heartbeat(worker_id: str, failures: int = 0) -> None:
    insert = sqlite_insert if engine.dialect.name == "sqlite" else postgresql_insert
    now = time.time()
    stmt = (
        insert(WorkerState)
        .values(id=worker_id, last_seen=now, version=VERSION, delivery_failures=failures)
        .on_conflict_do_update(
            index_elements=[WorkerState.id],
            set_={"last_seen": now, "version": VERSION, "delivery_failures": WorkerState.delivery_failures + failures},
        )
    )
    with SessionLocal.begin() as db:
        db.execute(stmt)


def healthy() -> bool:
    """Limit a container health check to this host, even on a shared database."""
    now = time.time()
    with SessionLocal() as db:
        return (
            db.scalar(
                select(WorkerState.id)
                .where(
                    WorkerState.id.startswith(f"{socket.gethostname()}:", autoescape=True),
                    WorkerState.last_seen.between(now - settings.worker_timeout, now + settings.worker_timeout),
                )
                .limit(1)
            )
            is not None
        )


def _finish(job: Future[int], kind: str, ident: int | str) -> int:
    try:
        return job.result()
    except Exception as exc:
        # Avoid logging exception values that may contain API keys, URLs or SQL parameters.
        log.error("job=%s id=%s error=%s", kind, ident, type(exc).__name__)
        return 1 if kind == "dispatch" else 0


def serve(policies: dict[str, Policy], approved: set[str], once: bool, stop: threading.Event) -> None:
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    jobs: dict[int, Future[int]] = {}
    delivery: Future[int] | None = None
    next_stale = next_cleanup = 0.0
    failed = 0
    with (
        ThreadPoolExecutor(settings.concurrency) as pool,
        ThreadPoolExecutor(8) as channels,
        ThreadPoolExecutor(1) as sender,
    ):
        queue = ChannelQueue(channels)
        try:
            while not stop.is_set():
                try:
                    if delivery and delivery.done():
                        failed += _finish(delivery, "dispatch", worker_id)
                        delivery = None
                    heartbeat(worker_id, failed)
                    failed = 0
                    if time.monotonic() >= next_cleanup:
                        next_cleanup = time.monotonic() + 60
                        if claim("cleanup", 86400):
                            cleanup()
                    if time.monotonic() >= next_stale:
                        next_stale = time.monotonic() + 15
                        if claim("stale", 15):
                            mark_stale()
                    if once:
                        # Synchronous CLI use should report job failures to the caller.
                        list(pool.map(lambda m: perform(m, policies.get(m.target_url), stop), due(approved)))
                        heartbeat(worker_id, dispatch(stop.is_set))
                        return
                    if delivery is None:
                        delivery = sender.submit(dispatch, stop.is_set, queue)
                    for ident, future in list(jobs.items()):
                        if future.done():
                            del jobs[ident]
                            _finish(future, "probe", ident)
                    for m in due(approved):
                        if len(jobs) >= settings.concurrency or stop.is_set():
                            break
                        if m.id not in jobs:
                            jobs[m.id] = pool.submit(perform, m, policies.get(m.target_url), stop)
                except Exception as exc:
                    if once:
                        raise
                    log.error("worker=%s scheduler_error=%s", worker_id, type(exc).__name__)
                    time.sleep(5)
                time.sleep(1)
        finally:
            # Running jobs finish inside the executor context. Interrupted jobs
            # release their token only, so a second worker cannot lose ownership.
            stop.set()
            log.info("worker=%s event=draining jobs=%d", worker_id, len(jobs))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow", type=approved_url, action="append", default=[])
    parser.add_argument("--policy", type=Path, help="Probe policy file (overrides PULSEWATCH_POLICY_JSON)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--healthcheck", action="store_true", help="Check this host's last worker heartbeat and exit")
    mode.add_argument("--preview-retention", action="store_true", help="Count eligible rows without deleting any")
    args = parser.parse_args()
    if args.preview_retention:
        import json

        require_schema()
        print(json.dumps(cleanup(preview=True), sort_keys=True))
        return
    if args.healthcheck:
        require_schema()
        if not healthy():
            raise SystemExit("No recent worker heartbeat on this host")
        return
    try:
        content = args.policy.read_bytes() if args.policy else os.getenv("PULSEWATCH_POLICY_JSON") or "{}"
        source = TypeAdapter(dict[str, Policy]).validate_json(content)
        policies = {approved_url(k): v for k, v in source.items()}
    except (ValueError, OSError):
        # Pydantic's raw validation errors may reveal sensitive headers.
        parser.error("Invalid probe policy. Check --policy or PULSEWATCH_POLICY_JSON")
    approved = set(args.allow) | set(policies)
    require_schema()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # httpx INFO logging includes secret-bearing notification endpoints.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stop = threading.Event()

    def terminate(signum: int, frame: FrameType | None) -> None:
        stop.set()

    previous = None
    if threading.current_thread() is threading.main_thread():
        previous = signal.signal(signal.SIGTERM, terminate)
    try:
        serve(policies, approved, args.once, stop)
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    main()
