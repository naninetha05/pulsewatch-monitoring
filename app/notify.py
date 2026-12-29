"""Encrypted notification destinations and a database-backed delivery queue."""

import argparse
import logging
import random
import secrets
import smtplib
import ssl
import sys
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from typing import Literal, cast
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, TypeAdapter, field_validator
from sqlalchemy import func, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal, get_db
from app.http_pool import deadline as network_deadline
from app.http_pool import http_client
from app.models import Alert, Channel, Delivery, Event, Monitor
from app.security import cipher, require_admin

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(require_admin)])


class ChannelError(ValueError):
    """Operator-facing messages with no configuration values."""


class Destination(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="", pattern=r"^[a-zA-Z0-9_.-]{0,80}$")
    kind: Literal["webhook", "slack", "discord", "telegram", "email"]
    url: str = ""
    token: str = ""
    chat_id: str = ""
    host: str = ""
    port: int = Field(default=465, ge=1, le=65535)
    sender: str = ""
    recipient: str = ""
    username: str = ""
    password: str = ""
    starttls: bool = False
    min_severity: Literal["warning", "critical"] = "warning"
    quiet_start: int = Field(default=0, ge=0, le=23)
    quiet_end: int = Field(default=0, ge=0, le=23)
    quiet_start_minute: int = Field(default=0, ge=0, le=59)
    quiet_end_minute: int = Field(default=0, ge=0, le=59)
    quiet_timezone: str = "UTC"
    critical_bypass: bool = True
    _delivery_key: str | None = PrivateAttr(default=None)

    @field_validator("quiet_timezone")
    @classmethod
    def valid_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Unknown timezone") from exc
        return value

    repeat_minutes: int = Field(default=0, ge=0)
    escalate_minutes: int = Field(default=0, ge=0)

    def identity(self) -> tuple[str, ...]:
        """Stable routing identity across retry, quiet-hour and credential edits."""
        if self.name:
            return ("name", self.name)
        if self.kind == "email":
            return (self.kind, self.host, self.recipient)
        if self.kind == "telegram":
            return (self.kind, self.chat_id)
        return (self.kind, self.url)

    def validate_route(self) -> None:
        if self.kind == "email":
            if not (self.host and self.sender and self.recipient):
                raise ChannelError("Missing email delivery settings")
        elif self.kind == "telegram":
            if not (self.token and self.chat_id):
                raise ChannelError("Missing Telegram delivery settings")
        elif not self.url.startswith("https://") or not urlsplit(self.url).hostname:
            raise ChannelError("Use an HTTPS webhook")


class DeliveryStatus(BaseModel):
    """No channel configuration, destination URLs or message text in the status API."""

    model_config = ConfigDict(from_attributes=True)
    id: int
    monitor_id: int | None
    incident_id: int | None
    channel: int | None
    kind: str
    severity: str
    due: float
    sent_at: float | None
    attempts: int
    failed: bool
    finished: bool
    deferred: bool | None
    last_error: str


@router.get("/deliveries", response_model=list[DeliveryStatus])
def deliveries(
    failed: bool | None = None,
    channel: int | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> list[DeliveryStatus]:
    stmt = select(Delivery)
    if failed is not None:
        stmt = stmt.where(Delivery.failed == failed)
    if channel is not None:
        stmt = stmt.where(Delivery.channel == channel)
    rows = db.scalars(stmt.order_by(Delivery.id.desc()).limit(limit).offset(offset))
    return [DeliveryStatus.model_validate(row) for row in rows]


def decode(channel: Channel) -> Destination:
    return Destination.model_validate_json(cipher().decrypt(channel.encrypted.encode()))


def configure(data: str) -> None:
    """Reconcile channel IDs in one transaction. Refuse to orphan queued notifications."""
    destinations = TypeAdapter(list[Destination]).validate_json(data)
    for dest in destinations:
        dest.validate_route()
    if len({d.identity() for d in destinations}) != len(destinations):
        raise ChannelError("Duplicate channel identity. Assign unique names.")
    with SessionLocal() as db:
        existing = list(db.scalars(select(Channel).order_by(Channel.id).with_for_update()))
        routes = {row.id: decode(row) for row in existing}
        for item in destinations:
            match = next((row for row in existing if routes[row.id].identity() == item.identity()), None)
            if match is None and item.name:
                # Allow legacy channels to gain a name without losing their queue.
                address = item.model_copy(update={"name": ""}).identity()
                match = next((row for row in existing if routes[row.id].identity() == address), None)
            if match is None:
                match = Channel()
                db.add(match)
            else:
                existing.remove(match)
            match.key = item.name or None
            match.encrypted = cipher().encrypt(item.model_dump_json().encode()).decode()
        for row in existing:
            if (
                db.scalar(
                    select(Delivery.id)
                    .where(Delivery.channel == row.id, Delivery.finished.is_(False), Delivery.failed.is_(False))
                    .limit(1)
                )
                is not None
            ):
                raise ChannelError("Cannot remove a channel with pending deliveries")
            db.execute(update(Delivery).where(Delivery.channel == row.id).values(original_channel=row.id))
            db.delete(row)
        db.commit()


def _body(monitor: Monitor, kind: str, severity: str, incident_id: int | None, opened_at: float, reason: str) -> str:
    # Do not forward query parameters, URL credentials or paths to providers.
    host = urlsplit(monitor.target_url).hostname
    when = datetime.fromtimestamp(opened_at, timezone.utc).isoformat(timespec="seconds")
    identity = f"Incident #{incident_id}" if incident_id is not None else f"Monitor #{monitor.id}"
    detail = f"{identity} · {host} · started {when}"
    if kind in {"closed", "summary"}:
        detail += f" · duration {max(0, int(time.time() - opened_at))}s"
    return f"{kind.title()} [{severity}] {monitor.name}\n{detail}\n{reason[:500]}"


def transition(
    db: Session, monitor: Monitor, kind: str, severity: str, incident_id: int | None = None, reason: str = ""
) -> None:
    db.add(Event(monitor_id=monitor.id, kind=kind, severity=severity))
    now = time.time()
    alert = db.get(Alert, incident_id) if incident_id is not None else None
    started = alert.created_at if alert else None
    opened_at = started.replace(tzinfo=started.tzinfo or timezone.utc).timestamp() if started else now
    legacy_reminders = set()
    suppressed = set()
    delivered: dict[int, str] = {}
    summaries: dict[int, str] = {}
    unclaimed = set()
    if kind in {"closed", "escalated", "downgraded"}:
        prior = db.scalars(
            select(Delivery)
            .where(
                Delivery.monitor_id == monitor.id,
                Delivery.kind.in_(("opened", "reminder", "escalated", "downgraded", "filtered", "superseded")),
                or_(Delivery.incident_id == incident_id, Delivery.incident_id.is_(None)),
            )
            .order_by(Delivery.id)
            .with_for_update()
        )
        for pending in prior:
            if pending.sent_at == 0 and pending.incident_id is None:
                legacy_reminders.add(pending.channel)
            if pending.channel is not None:
                if pending.sent_at is not None:
                    delivered[pending.channel] = pending.severity
                elif pending.kind != "superseded":
                    suppressed.add(pending.channel)
                    if not pending.delivery_key and not pending.finished:
                        unclaimed.add(pending.channel)
                    if pending.deferred or pending.retry_started:
                        summaries[pending.channel] = pending.severity
            if not pending.finished and not pending.failed:
                pending.finished = True
                pending.due = now
                pending.kind = "cancelled" if kind == "closed" else "superseded"
    for channel in db.scalars(select(Channel)):
        if channel.id in legacy_reminders:
            try:
                legacy = decode(channel)
            except Exception:
                logger.warning("Cannot determine legacy routing for channel %d", channel.id)
            else:
                if legacy.escalate_minutes and not legacy.repeat_minutes:
                    continue
        action = kind
        level = severity
        if kind == "closed":
            if channel.id in delivered:
                level = delivered[channel.id]
            elif channel.id in suppressed:
                if channel.id not in summaries:
                    # Even a very short outage can recover before the first poll.
                    try:
                        route = decode(channel)
                    except Exception:
                        logger.warning("Unavailable channel %d at recovery", channel.id)
                        continue
                    if route.escalate_minutes or (route.min_severity == "critical" and severity == "warning"):
                        continue
                    if channel.id not in unclaimed:
                        continue
                    summaries[channel.id] = severity
                action = "summary"
                level = summaries[channel.id]
        db.add(
            Delivery(
                monitor_id=monitor.id,
                channel=channel.id,
                kind=action,
                incident_id=incident_id,
                severity=level,
                opened_at=opened_at,
                body=_body(
                    monitor,
                    action,
                    level,
                    incident_id,
                    opened_at,
                    "Recovered before notification" if action == "summary" else reason,
                ),
                due=now,
            )
        )


def send(d: Destination, text: str) -> None:
    if d.kind == "email":
        msg = EmailMessage()
        msg["Subject"] = "PulseWatch incident"
        msg["From"] = d.sender
        msg["To"] = d.recipient
        msg.set_content(text)
        ctx = ssl.create_default_context()
        transport = (
            smtplib.SMTP(d.host, d.port, timeout=8)
            if d.starttls
            else smtplib.SMTP_SSL(d.host, d.port, timeout=8, context=ctx)
        )
        with transport as smtp:
            if d.starttls:
                smtp.starttls(context=ctx)
            if d.username:
                smtp.login(d.username, d.password)
            smtp.send_message(msg)
        return
    url = d.url
    payload: dict[str, object] = {"text": text}
    if d.kind == "telegram":
        url = f"https://api.telegram.org/bot{d.token}/sendMessage"
        payload["chat_id"] = d.chat_id
    if d.kind == "discord":
        payload = {"content": text, "allowed_mentions": {"parse": []}}
    if d.kind == "slack":
        payload = {"text": text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")}
    if not url.startswith("https://"):
        raise ChannelError("Use HTTPS")
    headers = {"Idempotency-Key": d._delivery_key} if d.kind == "webhook" and d._delivery_key else {}
    with network_deadline(8):
        http_client().post(url, json=payload, timeout=8, headers=headers).raise_for_status()


def quiet(d: Destination, hour: int, minute: int = 0) -> bool:
    start = d.quiet_start * 60 + d.quiet_start_minute
    end = d.quiet_end * 60 + d.quiet_end_minute
    return (hour * 60 + minute - start) % 1440 < (end - start) % 1440


def retry_delay(exc: Exception, attempt: int) -> float:
    delay = min(3600.0, 30.0 * 2 ** min(attempt, 7)) * random.uniform(0.85, 1)
    if isinstance(exc, httpx.HTTPStatusError):
        value = exc.response.headers.get("Retry-After")
        if value:
            try:
                seconds = float(value) if value.isdecimal() else parsedate_to_datetime(value).timestamp() - time.time()
                delay = max(delay, seconds)
            except (ValueError, TypeError, OverflowError, OSError):
                pass
    return delay


def _error(exc: Exception) -> str:
    # Exception messages may include a secret webhook path, token or recipient.
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP_{exc.response.status_code}"
    if isinstance(exc, smtplib.SMTPResponseException):
        return f"SMTP_{exc.smtp_code}"
    return type(exc).__name__


def _reminder(item: Delivery, monitor: Monitor) -> None:
    if item.kind != "reminder":
        item.kind = "reminder"
        item.body = _body(
            monitor, "reminder", item.severity, item.incident_id, item.opened_at or time.time(), "Incident still open"
        )


def _attempt(item: Delivery, channel: Channel, monitor: Monitor) -> None:
    dest = decode(channel)
    if dest.min_severity == "critical" and item.severity == "warning":
        item.finished = True
        item.kind = "filtered"
        return
    now = time.time()
    local = datetime.fromtimestamp(now, ZoneInfo(dest.quiet_timezone))
    if quiet(dest, local.hour, local.minute) and not (item.severity == "critical" and dest.critical_bypass):
        item.deferred = True
        item.due = now + 60 - local.second
        return
    if item.kind == "opened" and dest.escalate_minutes:
        deadline = (item.opened_at or now) + 60 * dest.escalate_minutes
        _reminder(item, monitor)
        if deadline > now:
            item.due = deadline
            return
    dest._delivery_key = item.delivery_key
    send(dest, item.body)
    item.delivery_key = None
    item.retry_started = None
    item.deferred = False
    item.sent_at = time.time()
    item.last_error = ""
    item.attempts = 0
    if dest.repeat_minutes and item.kind not in {"closed", "summary"}:
        _reminder(item, monitor)
        item.due = item.sent_at + 60 * dest.repeat_minutes
    else:
        item.finished = True
        item.due = item.sent_at


def _deliver(ident: int) -> int:
    """Claim before I/O. A cancelled or superseded lease cannot requeue a reminder."""
    lease = time.time() + 120
    with SessionLocal() as db:
        claimed = db.execute(
            update(Delivery)
            .where(
                Delivery.id == ident,
                Delivery.due <= time.time(),
                Delivery.failed.is_(False),
                Delivery.finished.is_(False),
            )
            .values(due=lease)
        )
        if not cast(CursorResult, claimed).rowcount:
            return 0
        item = db.get(Delivery, ident)
        if item is None:
            return 0
        if not item.delivery_key:
            item.delivery_key = secrets.token_hex(20)
        channel = db.get(Channel, item.channel)
        monitor = db.get(Monitor, item.monitor_id)
        if not channel or not monitor:
            item.failed = True
            item.last_error = "MissingChannelOrMonitor"
            db.commit()
            return 1
        db.commit()
    failed = 0
    try:
        _attempt(item, channel, monitor)
    except Exception as exc:
        item.last_error = _error(exc)
        item.attempts += 1
        now = time.time()
        item.retry_started = item.retry_started or now
        until = item.retry_started + 86400
        delay = retry_delay(exc, item.attempts)
        item.failed = item.attempts >= settings.delivery_max_attempts or now >= until or delay > 86400
        item.due = min(until, now + delay)
        logger.warning(
            "Delivery %d channel %d attempt %d failed (%s)", ident, item.channel, item.attempts, item.last_error
        )
        failed = 1
    with SessionLocal() as db:
        result = db.execute(
            update(Delivery)
            .where(Delivery.id == ident, Delivery.due == lease, Delivery.finished.is_(False))
            .values(
                kind=item.kind,
                body=item.body,
                due=item.due,
                sent_at=item.sent_at,
                failed=item.failed,
                finished=item.finished,
                attempts=item.attempts,
                last_error=item.last_error,
                retry_started=item.retry_started,
                deferred=item.deferred,
                delivery_key=item.delivery_key,
            )
        )
        if not cast(CursorResult, result).rowcount and not failed and item.sent_at is not None:
            # Recovery can race the network call. If the first notice is sent
            # after cancellation, its recipient still needs a resolution.
            closed = db.execute(
                update(Delivery)
                .where(Delivery.id == ident, Delivery.kind == "cancelled", Delivery.sent_at.is_(None))
                .values(sent_at=item.sent_at)
            )
            if cast(CursorResult, closed).rowcount:
                db.add(
                    Delivery(
                        channel=item.channel,
                        monitor_id=item.monitor_id,
                        kind="closed",
                        severity=item.severity,
                        incident_id=item.incident_id,
                        opened_at=item.opened_at,
                        body=_body(
                            monitor,
                            "closed",
                            item.severity,
                            item.incident_id,
                            item.opened_at or item.sent_at,
                            "Incident resolved during delivery",
                        ),
                        due=time.time(),
                    )
                )
        db.commit()
    return failed


def _channel_batch(channel: int, stop: Callable[[], bool] | None) -> int:
    with SessionLocal() as db:
        ids = list(
            db.scalars(
                select(Delivery.id)
                .where(
                    Delivery.channel == channel,
                    Delivery.due <= time.time(),
                    Delivery.failed.is_(False),
                    Delivery.finished.is_(False),
                )
                .order_by(Delivery.due, Delivery.id)
                .limit(50)
            )
        )
    for ident in ids:
        if stop and stop():
            break
        if _deliver(ident):
            # Give other channels a turn before retrying a slow destination.
            return 1
    return 0


class ChannelQueue:
    """Each channel has at most one active batch per worker, including across polls."""

    def __init__(self, pool: ThreadPoolExecutor):
        self.pool = pool
        self.jobs: dict[int, Future[int]] = {}

    def poll(self, stop: Callable[[], bool] | None, wait: bool = False) -> int:
        failures = 0
        for key, job in list(self.jobs.items()):
            if job.done():
                del self.jobs[key]
                failures += job.result()
        if stop and stop():
            return failures
        with SessionLocal() as db:
            channels = list(
                db.scalars(
                    select(Delivery.channel)
                    .where(Delivery.due <= time.time(), Delivery.finished.is_(False), Delivery.failed.is_(False))
                    .group_by(Delivery.channel)
                    .order_by(func.min(Delivery.due), Delivery.channel)
                )
            )
        for channel in channels:
            if channel is not None and channel not in self.jobs:
                self.jobs[channel] = self.pool.submit(_channel_batch, channel, stop)
        if wait:
            failures += sum(job.result() for job in self.jobs.values())
            self.jobs.clear()
        return failures


def dispatch(stop: Callable[[], bool] | None = None, queue: ChannelQueue | None = None) -> int:
    if queue is not None:
        return queue.poll(stop)
    with ThreadPoolExecutor(8) as pool:
        return ChannelQueue(pool).poll(stop, wait=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", action="store_true", help="Send one immediate test to each configured channel")
    args = parser.parse_args()
    if not args.test:
        configure(sys.stdin.read())
        return 0
    with SessionLocal() as db:
        channels = list(db.scalars(select(Channel).order_by(Channel.id)))
    if not channels:
        print("No notification channels configured.", file=sys.stderr)
        return 1
    failures = 0
    for channel in channels:
        try:
            send(decode(channel), "PulseWatch test notification")
            print(f"Channel {channel.id} sent")
        except Exception as exc:
            failures += 1
            print(f"Channel {channel.id} failed ({_error(exc)})", file=sys.stderr)
    return int(failures > 0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ChannelError as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit("Invalid channel file, encryption key or database configuration.")
