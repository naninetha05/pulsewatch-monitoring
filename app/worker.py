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
from app.incidents import ingest, mark_stale, retention_rules
from app.models import Lease, Maintenance, Metric, Monitor, WorkerState, utcnow
from app.notify import ChannelQueue, dispatch
from app.probes import Policy, run
from app.schemas import MetricIn

log = logging.getLogger("pulsewatch.worker")
VERSION = "3.0.0"


def approved_url(value: str) -> str:
    if any(c.isspace() for c in value) or "\\" in value:
        raise ValueError("Ambiguous target")
    url = HttpUrl(value)
    if not url.host or "*" in url.host or url.port == 0:
        raise ValueError("Explicit target required")
    if url.username or url.password or url.fragment is not None:
        raise ValueError("Use an HTTP(S) URL without credentials or fragments")
    return str(url)


def validate_policy(target: str, policy: Policy) -> None:
    """Reject credential exposure before any worker threads start."""
    for dest in [target, *policy.redirects]:
        approved_url(dest)
    if target.startswith("http://") and (policy.headers or policy.body or policy.kind == "docker"):
        raise ValueError("Headers, request bodies and container inspection require HTTPS")
    if policy.proxy:
        from urllib.parse import urlsplit

        proxy = urlsplit(policy.proxy)
        if (
            proxy.username is not None
            or proxy.query
            or proxy.fragment
            or proxy.path not in ("", "/")
            or proxy.port == 0
        ):
            raise ValueError("Use a proxy without embedded credentials or paths")
    for alternate in policy.alternates.values():
        validate_policy(target, alternate)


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
            or current.probe_kind != m.probe_kind
            or db.scalar(
                select(Maintenance.id).where(
                    Maintenance.monitor_id == m.id, Maintenance.start <= now, Maintenance.end > now
                )
            )
        ):
            db.execute(delete(Lease).where(Lease.key == key, Lease.token == token))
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
            deadline = current.interval_seconds + (
                current.grace_seconds if current.grace_seconds is not None else current.interval_seconds
            )
            if seconds < deadline:
                db.execute(
                    update(Lease)
                    .where(Lease.key == key, Lease.token == token)
                    .values(until=now + min(current.interval_seconds, deadline - seconds))
                )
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
        ingest(db, current, sample)
        return 1


def eligible(approved: set[str], now: float):
    active = select(Maintenance.id).where(
        Maintenance.monitor_id == Monitor.id, Maintenance.start <= now, Maintenance.end > now
    )
    return (
        select(Monitor)
        .outerjoin(Lease, Lease.key == "monitor:" + Monitor.id.cast(Lease.key.type))
        .where(
            Monitor.enabled.is_(True),
            Monitor.target_url.in_(approved),
            ~active.exists(),
            Lease.until.is_(None) | (Lease.until <= now),
        )
    )


def due(approved: set[str], limit: int | None = None, busy: tuple[int, ...] = ()) -> list[Monitor]:
    with SessionLocal() as db:
        stmt = eligible(approved, time.time()).order_by(Lease.until.asc().nulls_first(), Monitor.id)
        if busy:
            stmt = stmt.where(Monitor.id.not_in(busy))
        return list(db.scalars(stmt.limit(limit)))


def selected(m: Monitor, policies: dict[str, Policy]) -> Policy | None:
    base = policies.get(m.target_url)
    if not m.probe_kind or m.probe_kind == (base.kind if base else "http"):
        return base
    if base and m.probe_kind in base.alternates:
        return base.alternates[m.probe_kind]
    raise ValueError("Unapproved check type")


def inventory(approved: set[str], policies: dict[str, Policy]) -> float:
    now = time.time()
    with SessionLocal.begin() as db:
        allowed = []
        for m in db.scalars(select(Monitor).order_by(Monitor.id)):
            try:
                selected(m, policies)
                ok = m.target_url in approved
            except ValueError:
                ok = False
            if m.approval != ok:
                m.approval = ok
            if ok:
                allowed.append(m.id)
        if not allowed:
            return 0
        first = db.execute(
            eligible(approved, now)
            .where(Monitor.id.in_(allowed))
            .with_only_columns(Monitor.created_at, Lease.until)
            .order_by(Lease.until.asc().nulls_first(), Monitor.created_at)
            .limit(1)
        ).first()
        return max(0, now - first[1] if first[1] is not None else age(first[0])) if first else 0


def scheduled(m: Monitor, policies: dict[str, Policy], stop: threading.Event) -> int:
    try:
        policy = selected(m, policies)
    except ValueError:
        claim(f"monitor:{m.id}", 15)
        return 0
    return perform(m, policy, stop)


def retention_cutoff():
    return (utcnow() - timedelta(days=settings.retention_days)).replace(minute=0, second=0, microsecond=0)


def cleanup(preview: bool = False, cutoff: datetime | None = None) -> dict[str, int]:
    from sqlalchemy import func

    from app.models import bump_status

    cutoff = cutoff or retention_cutoff()
    with SessionLocal() as db:
        counts = {}
        for model, condition in retention_rules(cutoff):
            if preview:
                counts[model.__tablename__] = db.scalar(select(func.count()).select_from(model).where(condition)) or 0
            else:
                db.execute(delete(model).where(condition))
        expired = (WorkerState.id != "archive") & (
            WorkerState.last_seen < min(cutoff.timestamp(), time.time() - settings.worker_timeout)
        )
        if preview:
            counts["worker_states"] = db.scalar(select(func.count()).select_from(WorkerState).where(expired)) or 0
        else:
            # Fold retired counters into one non-live row, atomically with removal.
            retired = db.scalars(delete(WorkerState).where(expired).returning(WorkerState.delivery_failures))
            total = sum(retired)
            if total:
                insert = sqlite_insert if engine.dialect.name == "sqlite" else postgresql_insert
                db.execute(
                    insert(WorkerState)
                    .values(id="archive", version=VERSION, last_seen=0, delivery_failures=total)
                    .on_conflict_do_update(
                        index_elements=[WorkerState.id],
                        set_={"delivery_failures": WorkerState.delivery_failures + total},
                    )
                )
            bump_status(db)
            db.commit()
        return counts


def heartbeat(worker_id: str, failures: int = 0, lag: float = 0) -> None:
    insert = sqlite_insert if engine.dialect.name == "sqlite" else postgresql_insert
    now = time.time()
    stmt = (
        insert(WorkerState)
        .values(id=worker_id, last_seen=now, version=VERSION, lag_seconds=lag, delivery_failures=failures)
        .on_conflict_do_update(
            index_elements=[WorkerState.id],
            set_={
                "lag_seconds": lag,
                "last_seen": now,
                "version": VERSION,
                "delivery_failures": WorkerState.delivery_failures + failures,
            },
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


def watchdog(url: str):
    from app.http_pool import http_client

    try:
        with http_client().stream("GET", url, timeout=4) as response:
            response.raise_for_status()
    except Exception:
        log.warning("Watchdog ping failed")


def serve(policies: dict[str, Policy], approved: set[str], once: bool, stop: threading.Event) -> None:
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    jobs: dict[int, Future[int]] = {}
    delivery: Future[int] | None = None
    from app.subscriptions import deliver

    mailing = None
    next_mail = 0.0
    next_stale = next_cleanup = next_state = next_delivery = next_ping = 0.0
    wake = threading.Event()
    lag = 0.0
    failed = 0
    with (
        ThreadPoolExecutor(settings.concurrency) as pool,
        ThreadPoolExecutor(8) as channels,
        ThreadPoolExecutor(1) as sender,
        ThreadPoolExecutor(1) as mailer,
    ):
        queue = ChannelQueue(channels)
        try:
            while not stop.is_set():
                try:
                    if delivery and delivery.done():
                        failed += _finish(delivery, "dispatch", worker_id)
                        delivery = None
                    wake.clear()
                    tick = time.monotonic()
                    if tick >= next_state or failed:
                        if tick >= next_state:
                            lag = inventory(approved, policies)
                            next_state = tick + min(5, settings.worker_timeout / 2)
                        heartbeat(worker_id, failed, lag)
                        failed = 0
                        if settings.watchdog_url and tick >= next_ping and lag < settings.worker_timeout:
                            next_ping = tick + 30
                            sender.submit(watchdog, settings.watchdog_url)
                    if time.monotonic() >= next_cleanup:
                        next_cleanup = time.monotonic() + 60
                        if claim("cleanup", 86400):
                            cleanup()
                    if time.monotonic() >= next_stale:
                        next_stale = time.monotonic() + 15
                        if claim("stale", 15):
                            mark_stale()
                    if settings.subscription_channel and tick >= next_mail and (mailing is None or mailing.done()):
                        next_mail = tick + 15
                        if mailing and mailing.exception():
                            log.error("Subscription delivery failed")
                        mailing = mailer.submit(deliver)
                    if once:
                        # Synchronous CLI use should report job failures to the caller.
                        list(pool.map(lambda m: scheduled(m, policies, stop), due(approved)))
                        heartbeat(worker_id, dispatch(stop.is_set))
                        return
                    if delivery is None and tick >= next_delivery:
                        next_delivery = tick + 0.5
                        delivery = sender.submit(dispatch, stop.is_set, queue)
                    for ident, future in list(jobs.items()):
                        if future.done():
                            del jobs[ident]
                            _finish(future, "probe", ident)
                    free = settings.concurrency - len(jobs)
                    for m in due(approved, free, tuple(jobs)) if free else ():
                        if len(jobs) >= settings.concurrency or stop.is_set():
                            break
                        if m.id not in jobs:
                            jobs[m.id] = pool.submit(scheduled, m, policies, stop)
                            jobs[m.id].add_done_callback(lambda _: wake.set())
                except Exception as exc:
                    if once:
                        raise
                    log.error("worker=%s scheduler_error=%s", worker_id, type(exc).__name__)
                    time.sleep(5)
                if jobs:
                    wake.wait(0.5)
                time.sleep(0 if jobs else 0.25)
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
        cutoff = retention_cutoff()
        print(json.dumps(dict(cleanup(preview=True, cutoff=cutoff), cutoff_utc=cutoff.isoformat()), sort_keys=True))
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
        if len(policies) != len(source):
            raise ValueError("Conflicting normalized targets")
        for target, policy in policies.items():
            validate_policy(target, policy)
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
